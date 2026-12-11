import builtins
import re
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.template.loader import render_to_string
from django.urls import reverse
from weasyprint import HTML

from core.models import CompanySettings

from .models import Customer, Document, DocumentItem, DocumentType
from .views import _print_context


class DocumentModelTests(TestCase):
	@classmethod
	def setUpTestData(cls):
		cls.user = get_user_model().objects.create_user(username="staff", password="test-password")

	def setUp(self):
		self.client.force_login(self.user)

	def make_document(self, doc_type=DocumentType.QUOTATION, **kwargs):
		return Document.objects.create(
			doc_type=doc_type,
			client_name="Example Client",
			created_by=self.user,
			**kwargs,
		)

	def test_number_sequences_are_independent(self):
		quotation = self.make_document()
		invoice = self.make_document(DocumentType.INVOICE)
		next_quotation = self.make_document()

		self.assertEqual(quotation.number, "QT-0001")
		self.assertEqual(invoice.number, "INV-0001")
		self.assertEqual(next_quotation.number, "QT-0002")
		self.assertEqual(invoice.status, Document.Status.UNPAID)

	def test_quotation_register_has_direct_pdf_download_and_delete_actions(self):
		quotation = self.make_document()

		response = self.client.get(reverse("documents:list"), {"type": "quotation"})

		self.assertContains(response, reverse("documents:pdf", args=(quotation.pk,)))
		self.assertContains(response, reverse("documents:delete", args=(quotation.pk,)))
		self.assertContains(response, f'download="{quotation.number}.pdf"')

	def test_only_post_can_delete_quotations(self):
		quotation = self.make_document()

		get_response = self.client.get(reverse("documents:delete", args=(quotation.pk,)))
		self.assertEqual(get_response.status_code, 405)
		self.assertTrue(Document.objects.filter(pk=quotation.pk).exists())

		response = self.client.post(reverse("documents:delete", args=(quotation.pk,)))

		self.assertRedirects(response, f"{reverse('documents:list')}?type=quotation")
		self.assertFalse(Document.objects.filter(pk=quotation.pk).exists())

	def test_delete_endpoint_rejects_invoices(self):
		invoice = self.make_document(DocumentType.INVOICE)

		response = self.client.post(reverse("documents:delete", args=(invoice.pk,)))

		self.assertEqual(response.status_code, 403)
		self.assertTrue(Document.objects.filter(pk=invoice.pk).exists())

	def test_vat_example_and_half_up_rounding(self):
		quotation = self.make_document()
		DocumentItem.objects.create(
			document=quotation,
			description="Electrical installation",
			quantity=Decimal("1139000.00"),
			unit_price=Decimal("1.00"),
		)
		quotation.recalculate_totals()

		self.assertEqual(quotation.subtotal, Decimal("1139000.00"))
		self.assertEqual(quotation.vat_amount, Decimal("182240.00"))
		self.assertEqual(quotation.total, Decimal("1321240.00"))

		settings = CompanySettings.load()
		settings.vat_rate = Decimal("10.00")
		settings.save()
		rounded = self.make_document()
		DocumentItem.objects.create(
			document=rounded,
			description="Rounding check",
			quantity=Decimal("1.00"),
			unit_price=Decimal("0.05"),
		)
		rounded.recalculate_totals()
		self.assertEqual(rounded.vat_amount, Decimal("0.01"))

	def test_vat_can_be_disabled(self):
		quotation = self.make_document(apply_vat=False)
		DocumentItem.objects.create(
			document=quotation,
			description="Cable",
			quantity=Decimal("2.00"),
			unit_price=Decimal("100.00"),
		)
		quotation.recalculate_totals()

		self.assertEqual(quotation.vat_amount, Decimal("0.00"))
		self.assertEqual(quotation.total, Decimal("200.00"))

	def test_payment_terms_are_stored_for_quotation(self):
		quotation = self.make_document(payment_terms=Document.PaymentTerms.CREDIT)

		self.assertEqual(quotation.payment_terms, Document.PaymentTerms.CREDIT)

	def test_duplicate_document_copies_items_and_creates_new_number(self):
		quotation = self.make_document(doc_type=DocumentType.QUOTATION)
		customer = Customer.objects.create(name="Saved Client")
		quotation.customer = customer
		quotation.save(update_fields=["customer"])
		DocumentItem.objects.create(
			document=quotation,
			description="Cable",
			quantity=Decimal("2.00"),
			unit_price=Decimal("100.00"),
		)
		quotation.recalculate_totals()

		response = self.client.post(reverse("documents:duplicate", args=(quotation.pk,)))

		self.assertRedirects(response, reverse("documents:edit", args=(Document.objects.latest("pk").pk,)))
		duplicate = Document.objects.order_by("-pk").first()
		self.assertNotEqual(duplicate.pk, quotation.pk)
		self.assertEqual(duplicate.number, "QT-0002")
		self.assertEqual(duplicate.client_name, quotation.client_name)
		self.assertEqual(duplicate.customer, customer)
		self.assertEqual(duplicate.items.count(), 1)
		self.assertEqual(duplicate.items.first().description, "Cable")

	def test_convert_quotation_to_invoice_links_original_document(self):
		quotation = self.make_document(
			doc_type=DocumentType.QUOTATION,
			invoice_number="CLIENT-INV-042",
			lpo_number="LPO-2026-009",
		)
		customer = Customer.objects.create(name="Saved Client")
		quotation.customer = customer
		quotation.save(update_fields=["customer"])
		DocumentItem.objects.create(
			document=quotation,
			description="Lighting circuit",
			quantity=Decimal("3.00"),
			unit_price=Decimal("250.00"),
		)
		quotation.recalculate_totals()

		response = self.client.post(reverse("documents:convert", args=(quotation.pk,)))

		self.assertRedirects(response, reverse("documents:print", args=(Document.objects.exclude(pk=quotation.pk).get().pk,)))
		quotation.refresh_from_db()
		converted = quotation.conversions.get()
		self.assertEqual(converted.doc_type, DocumentType.INVOICE)
		self.assertEqual(converted.status, Document.Status.UNPAID)
		self.assertEqual(converted.converted_from, quotation)
		self.assertEqual(converted.customer, customer)
		self.assertEqual(converted.invoice_number, "CLIENT-INV-042")
		self.assertEqual(converted.lpo_number, "LPO-2026-009")
		self.assertEqual(quotation.status, Document.Status.CONVERTED)

	def test_mark_invoice_paid_records_payment(self):
		invoice = self.make_document(doc_type=DocumentType.INVOICE)
		invoice.status = Document.Status.UNPAID
		invoice.save(update_fields=["status"])

		response = self.client.post(
			reverse("documents:mark-paid", args=(invoice.pk,)),
			{"paid_date": "2026-09-29", "payment_method": "mpesa"},
		)

		self.assertRedirects(response, reverse("documents:print", args=(invoice.pk,)))
		invoice.refresh_from_db()
		self.assertEqual(invoice.status, Document.Status.PAID)
		self.assertEqual(invoice.paid_date.isoformat(), "2026-09-29")
		self.assertEqual(invoice.payment_method, Document.PaymentMethod.MPESA)

	def test_existing_quotation_can_be_edited(self):
		quotation = self.make_document(status=Document.Status.SENT)
		item = DocumentItem.objects.create(
			document=quotation,
			description="Cable",
			quantity=Decimal("2.00"),
			unit_price=Decimal("100.00"),
		)
		original_number = quotation.number

		response = self.client.post(
			reverse("documents:edit", args=(quotation.pk,)),
			{
				"issue_date": quotation.issue_date.isoformat(),
				"valid_until": "",
				"due_date": "",
				"client_name": "Updated Client",
				"client_phone": "",
				"client_email": "",
				"client_address": "",
				"client_pin": "",
				"invoice_number": "CLIENT-INV-020",
				"lpo_number": "LPO-020",
				"notes": "",
				"payment_terms": "cash",
				"apply_vat": "on",
				"items-TOTAL_FORMS": "2",
				"items-INITIAL_FORMS": "1",
				"items-MIN_NUM_FORMS": "1",
				"items-MAX_NUM_FORMS": "30",
				"items-0-id": str(item.pk),
				"items-0-description": "Installed cable",
				"items-0-quantity": "3.00",
				"items-0-unit_price": "150.00",
				"items-1-id": "",
				"items-1-description": "",
				"items-1-quantity": "",
				"items-1-unit_price": "",
			},
		)

		self.assertRedirects(response, reverse("documents:list"))
		quotation.refresh_from_db()
		self.assertEqual(quotation.number, original_number)
		self.assertEqual(quotation.status, Document.Status.SENT)
		self.assertEqual(quotation.client_name, "Updated Client")
		self.assertEqual(quotation.invoice_number, "CLIENT-INV-020")
		self.assertEqual(quotation.lpo_number, "LPO-020")
		self.assertEqual(quotation.items.get().description, "Installed cable")
		self.assertEqual(quotation.total, Decimal("522.00"))


class DocumentFormTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username="staff", password="test-password")
		self.client.force_login(self.user)

	def test_create_form_shows_30_item_limit(self):
		response = self.client.get(f"{reverse('documents:create')}?type=quotation")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["item_formset"].max_num, 30)
		self.assertContains(response, "data-max-items=\"30\"")
		self.assertContains(response, "You can add up to 30 items.")

	def test_create_form_saves_document_and_items(self):
		response = self.client.post(
			reverse("documents:create"),
			{
				"doc_type": "quotation",
				"issue_date": "2026-09-28",
				"valid_until": "",
				"due_date": "",
				"client_name": "Example Client",
				"invoice_number": "CLIENT-INV-100",
				"lpo_number": "LPO-100",
				"client_phone": "",
				"client_email": "",
				"client_address": "",
				"client_pin": "",
				"notes": "",
				"apply_vat": "on",
				"items-TOTAL_FORMS": "1",
				"items-INITIAL_FORMS": "0",
				"items-MIN_NUM_FORMS": "1",
				"items-MAX_NUM_FORMS": "30",
				"items-0-description": "Cable",
				"items-0-quantity": "2.00",
				"items-0-unit_price": "1000.00",
				"items-0-id": "",
			},
		)

		self.assertRedirects(response, reverse("documents:list"))
		document = Document.objects.get()
		self.assertEqual(document.number, "QT-0001")
		self.assertEqual(document.created_by, self.user)
		self.assertEqual(document.subtotal, Decimal("2000.00"))
		self.assertEqual(document.vat_amount, Decimal("320.00"))
		self.assertEqual(document.total, Decimal("2320.00"))
		self.assertEqual(document.invoice_number, "CLIENT-INV-100")
		self.assertEqual(document.lpo_number, "LPO-100")
		self.assertEqual(document.items.count(), 1)
		self.assertIsNone(document.customer)

	def _create_form_data_with_items(self, item_count):
		data = {
			"doc_type": "quotation",
			"issue_date": "2026-09-28",
			"valid_until": "",
			"due_date": "",
			"client_name": "Example Client",
			"invoice_number": "",
			"lpo_number": "",
			"client_phone": "",
			"client_email": "",
			"client_address": "",
			"client_pin": "",
			"notes": "",
			"payment_terms": "cash",
			"apply_vat": "on",
			"items-TOTAL_FORMS": str(item_count),
			"items-INITIAL_FORMS": "0",
			"items-MIN_NUM_FORMS": "1",
			"items-MAX_NUM_FORMS": "30",
		}
		for index in range(item_count):
			data.update({
				f"items-{index}-id": "",
				f"items-{index}-description": f"Electrical item {index + 1}",
				f"items-{index}-quantity": "1.00",
				f"items-{index}-unit_price": "10.00",
			})
		return data

	def test_create_form_saves_up_to_30_items(self):
		response = self.client.post(
			reverse("documents:create"),
			self._create_form_data_with_items(30),
		)

		self.assertRedirects(response, reverse("documents:list"))
		document = Document.objects.get()
		self.assertEqual(document.items.count(), 30)
		self.assertEqual(document.subtotal, Decimal("300.00"))

	def test_create_form_rejects_more_than_30_items(self):
		response = self.client.post(
			reverse("documents:create"),
			self._create_form_data_with_items(31),
		)

		self.assertEqual(response.status_code, 200)
		self.assertFalse(Document.objects.exists())
		self.assertTrue(response.context["item_formset"].non_form_errors())

	def test_create_form_can_select_saved_customer(self):
		customer = Customer.objects.create(
			name="Saved Electrical Client",
			phone="0712345678",
			email="client@example.com",
			address="Nairobi",
			pin="P123456789A",
		)
		response = self.client.post(
			reverse("documents:create"),
			{
				"doc_type": "quotation",
				"issue_date": "2026-09-28",
				"valid_until": "",
				"due_date": "",
				"customer": str(customer.pk),
				"client_name": customer.name,
				"client_phone": customer.phone,
				"client_email": customer.email,
				"client_address": customer.address,
				"client_pin": customer.pin,
				"notes": "",
				"payment_terms": "cash",
				"apply_vat": "on",
				"items-TOTAL_FORMS": "1",
				"items-INITIAL_FORMS": "0",
				"items-MIN_NUM_FORMS": "1",
				"items-MAX_NUM_FORMS": "30",
				"items-0-description": "Cable",
				"items-0-quantity": "1.00",
				"items-0-unit_price": "100.00",
				"items-0-id": "",
			},
		)

		self.assertRedirects(response, reverse("documents:list"))
		document = Document.objects.get()
		self.assertEqual(document.customer, customer)
		self.assertEqual(document.client_name, customer.name)
		self.assertEqual(document.client_phone, customer.phone)
		self.assertEqual(document.client_address, customer.address)

	def test_create_form_offers_saved_customers_and_manual_entry(self):
		Customer.objects.create(name="Saved Electrical Client")

		response = self.client.get(reverse("documents:create"))

		self.assertContains(response, 'id="id_customer"')
		self.assertContains(response, "Saved Electrical Client")
		self.assertContains(response, "Or enter the client details manually below.")

	def test_create_form_without_vat_saves_subtotal_as_total(self):
		response = self.client.post(
			reverse("documents:create"),
			{
				"doc_type": "quotation",
				"issue_date": "2026-09-28",
				"valid_until": "",
				"due_date": "",
				"client_name": "Example Client",
				"client_phone": "",
				"client_email": "",
				"client_address": "",
				"client_pin": "",
				"notes": "",
				"items-TOTAL_FORMS": "1",
				"items-INITIAL_FORMS": "0",
				"items-MIN_NUM_FORMS": "1",
				"items-MAX_NUM_FORMS": "30",
				"items-0-description": "Cable",
				"items-0-quantity": "2.00",
				"items-0-unit_price": "1000.00",
				"items-0-id": "",
			},
		)

		self.assertRedirects(response, reverse("documents:list"))
		document = Document.objects.get()
		self.assertFalse(document.apply_vat)
		self.assertEqual(document.vat_amount, Decimal("0.00"))
		self.assertEqual(document.total, document.subtotal)

	def test_create_form_shows_optional_vat_control(self):
		response = self.client.get(reverse("documents:create"))

		self.assertContains(response, 'id="id_apply_vat"')
		self.assertContains(response, "Apply VAT (16.00%)")
		self.assertContains(response, "Untick to create this document without VAT.")

	def test_create_invoice_form_saves_with_unpaid_status(self):
		response = self.client.post(
			reverse("documents:create"),
			{
				"doc_type": "invoice",
				"issue_date": "2026-09-28",
				"valid_until": "",
				"due_date": "",
				"client_name": "Invoice Client",
				"client_phone": "",
				"client_email": "",
				"client_address": "",
				"client_pin": "",
				"notes": "",
				"payment_terms": "cash",
				"apply_vat": "on",
				"items-TOTAL_FORMS": "1",
				"items-INITIAL_FORMS": "0",
				"items-MIN_NUM_FORMS": "1",
				"items-MAX_NUM_FORMS": "30",
				"items-0-description": "Installation",
				"items-0-quantity": "1.00",
				"items-0-unit_price": "1000.00",
				"items-0-id": "",
			},
		)

		self.assertRedirects(response, reverse("documents:list"))
		invoice = Document.objects.get()
		self.assertEqual(invoice.doc_type, DocumentType.INVOICE)
		self.assertEqual(invoice.status, Document.Status.UNPAID)

	def test_document_pages_require_login(self):
		self.client.logout()

		response = self.client.get(reverse("documents:list"))

		self.assertRedirects(response, f"{reverse('login')}?next={reverse('documents:list')}")


class DocumentRegisterTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username="register-user", password="test-password")
		self.client.force_login(self.user)

	def test_sales_register_contains_only_paid_invoices(self):
		paid_invoice = Document.objects.create(
			doc_type=DocumentType.INVOICE,
			client_name="Paid Client",
			created_by=self.user,
			status=Document.Status.PAID,
		)
		Document.objects.create(
			doc_type=DocumentType.INVOICE,
			client_name="Unpaid Client",
			created_by=self.user,
		)
		Document.objects.create(
			doc_type=DocumentType.QUOTATION,
			client_name="Quoted Client",
			created_by=self.user,
		)

		response = self.client.get(reverse("documents:list"), {"type": "sales"})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, paid_invoice.number)
		self.assertContains(response, "Paid Client")
		self.assertNotContains(response, "Unpaid Client")
		self.assertNotContains(response, "Quoted Client")

	def test_register_search_and_pagination(self):
		for index in range(21):
			Document.objects.create(
				doc_type=DocumentType.QUOTATION,
				client_name=f"Client {index:02d}",
				created_by=self.user,
			)

		first_page = self.client.get(reverse("documents:list"), {"type": "quotation"})
		search_result = self.client.get(
			reverse("documents:list"), {"type": "quotation", "q": "Client 20"}
		)

		self.assertEqual(first_page.context["page_obj"].paginator.count, 21)
		self.assertTrue(first_page.context["page_obj"].has_next())
		self.assertEqual(search_result.context["page_obj"].paginator.count, 1)
		self.assertContains(search_result, "Client 20")


class CustomerManagementTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(
			username="customers", password="test-password"
		)
		self.client.force_login(self.user)

	def test_customer_can_be_added_and_updated(self):
		response = self.client.post(
			reverse("documents:customer-create"),
			{
				"name": "Example Customer",
				"phone": "0712345678",
				"email": "customer@example.com",
				"address": "Nairobi",
				"pin": "P123456789A",
			},
		)

		customer = Customer.objects.get()
		self.assertRedirects(response, reverse("documents:customers"))
		self.assertContains(self.client.get(reverse("documents:customers")), "Example Customer")

		response = self.client.post(
			reverse("documents:customer-edit", args=(customer.pk,)),
			{
				"name": "Updated Customer",
				"phone": customer.phone,
				"email": customer.email,
				"address": customer.address,
				"pin": customer.pin,
			},
		)

		self.assertRedirects(response, reverse("documents:customers"))
		customer.refresh_from_db()
		self.assertEqual(customer.name, "Updated Customer")

	def test_customer_pages_require_login(self):
		self.client.logout()

		response = self.client.get(reverse("documents:customers"))

		self.assertRedirects(response, f"{reverse('login')}?next={reverse('documents:customers')}")


class DocumentPrintTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username="printer", password="test-password")
		self.client.force_login(self.user)
		self.document = Document.objects.create(
			doc_type=DocumentType.INVOICE,
			client_name="Example Client",
			created_by=self.user,
		)
		for description in ("Supply and installation", "Electrical materials"):
			DocumentItem.objects.create(
				document=self.document,
				description=description,
				quantity=Decimal("1.00"),
				unit_price=Decimal("1000.00"),
			)
		self.document.recalculate_totals()

	def render_pdf_pages(self):
		context = {**_print_context(self.document), "pdf_mode": True}
		markup = render_to_string("documents/print.html", context)
		return HTML(string=markup, base_url="http://testserver/").render().pages

	def test_print_view_shows_document_and_print_action(self):
		response = self.client.get(reverse("documents:print", args=(self.document.pk,)))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.document.number)
		self.assertContains(response, "window.print()")
		self.assertContains(response, "Banking Details")
		self.assertContains(response, "Terms & Conditions")
		self.assertContains(response, "Goods once sold are not returnable")
		self.assertContains(response, "Official Bank Account details remain unchanged")
		self.assertContains(response, "data:image/png;base64")
		self.assertContains(response, "Banking Details")
		self.assertContains(response, "Payable To")
		self.assertContains(response, "Tripple Phase Electricals Limited")
		self.assertContains(response, "P051777360U")
		self.assertContains(response, "Currency: KES")
		self.assertContains(response, "No.")
		self.assertNotContains(response, "KRA PIN:")
		self.assertNotContains(response, "Payment term")
		self.assertNotContains(response, "Prepared for")
		self.assertNotContains(response, "Other Details")
		self.assertNotContains(response, "Authorized signature")
		self.assertNotContains(response, "Prepared by")
		self.assertNotContains(response, "Jacinta")

	def test_invoice_heading_precedes_unlabelled_number_and_lpo(self):
		self.document.invoice_number = "CLIENT-INV-401"
		self.document.lpo_number = "LPO-401"
		self.document.save(update_fields=["invoice_number", "lpo_number"])

		response = self.client.get(reverse("documents:print", args=(self.document.pk,)))
		content = response.content.decode()

		self.assertEqual(response.status_code, 200)
		self.assertLess(content.index(">INVOICE</h1>"), content.index("CLIENT-INV-401"))
		self.assertLess(content.index("CLIENT-INV-401"), content.index("LPO-401"))
		self.assertNotContains(response, "Invoice No:")
		self.assertNotContains(response, "LPO No:")
		self.assertContains(response, "color: #171717")

	def test_quotation_heading_is_black_and_precedes_unlabelled_number(self):
		quotation = Document.objects.create(
			doc_type=DocumentType.QUOTATION,
			client_name="Quotation client",
			created_by=self.user,
		)

		response = self.client.get(reverse("documents:print", args=(quotation.pk,)))
		content = response.content.decode()

		number_markup = f'<div class="document-number">{quotation.number}</div>'
		self.assertLess(content.index(">QUOTATION</h1>"), content.index(number_markup))
		self.assertContains(response, "color: #171717")

	def test_issue_date_is_right_aligned_next_to_client_above_items(self):
		quotation = Document.objects.create(
			doc_type=DocumentType.QUOTATION,
			client_name="Quotation client",
			created_by=self.user,
		)

		for document in (self.document, quotation):
			with self.subTest(doc_type=document.doc_type):
				response = self.client.get(reverse("documents:print", args=(document.pk,)))
				content = response.content.decode()
				client_position = content.index(f'class="client-name">{document.client_name}</p>')
				date_position = content.index('<div class="date-details">')
				items_position = content.index('<table class="items">')

				self.assertEqual(response.status_code, 200)
				self.assertLess(client_position, date_position)
				self.assertLess(date_position, items_position)
				self.assertIn(".metadata { display: flex;", content)
				self.assertIn(".date-details { margin-top: 4px; text-align: right; }", content)
				if document.doc_type == DocumentType.QUOTATION:
					self.assertNotContains(response, "Valid until")

	def test_print_view_omits_contact_numbers_and_due_date(self):
		self.document.client_phone = "0712345678"
		self.document.due_date = date(2026, 12, 31)
		self.document.save(update_fields=["client_phone", "due_date"])

		response = self.client.get(reverse("documents:print", args=(self.document.pk,)))

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, "0712345678")
		self.assertNotContains(response, "0748645468")
		self.assertNotContains(response, "info@tripplephaseelectricals.com")
		self.assertNotContains(response, 'class="company-name"')
		self.assertNotContains(response, "Due date")

	def test_item_table_uses_fixed_columns_and_right_aligned_number_headings(self):
		response = self.client.get(reverse("documents:print", args=(self.document.pk,)))
		content = response.content.decode()

		self.assertIn(".items { margin-top: 6px; table-layout: fixed; }", content)
		self.assertIn(
			'<colgroup><col style="width:6%"><col style="width:48%"><col style="width:8%">'
			'<col style="width:18%"><col style="width:20%"></colgroup>',
			content,
		)
		self.assertIn('<th class="number">Unit price (KES)</th>', content)

	def test_print_view_omits_vat_when_disabled(self):
		self.document.apply_vat = False
		self.document.save(update_fields=["apply_vat"])
		self.document.recalculate_totals()

		response = self.client.get(reverse("documents:print", args=(self.document.pk,)))

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, "VAT (16.00%)")

	def test_pdf_download_returns_valid_pdf(self):
		response = self.client.get(reverse("documents:pdf", args=(self.document.pk,)))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response["Content-Type"], "application/pdf")
		self.assertIn("attachment; filename=", response["Content-Disposition"])
		self.assertTrue(response.content.startswith(b"%PDF-"))

	def test_pdf_download_falls_back_when_native_dependencies_are_missing(self):
		original_import = builtins.__import__
		pdf_url = reverse("documents:pdf", args=(self.document.pk,))
		for item_number in range(90):
			DocumentItem.objects.create(
				document=self.document,
				description=f"Electrical supply item {item_number:03d}",
				quantity=Decimal("2.00"),
				unit_price=Decimal("1250.00"),
			)

		def fail_weasyprint_import(name, *args, **kwargs):
			if name == "weasyprint":
				raise OSError("Missing native library")
			return original_import(name, *args, **kwargs)

		with self.assertLogs("documents.views", level="ERROR"):
			with patch("builtins.__import__", side_effect=fail_weasyprint_import):
				response = self.client.get(pdf_url)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response["Content-Type"], "application/pdf")
		self.assertIn("attachment; filename=", response["Content-Disposition"])
		self.assertTrue(response.content.startswith(b"%PDF-"))
		page_count = len(re.findall(rb"/Type\s*/Page\b", response.content))
		self.assertGreater(page_count, 1)
		self.assertLessEqual(page_count, 4)

	def test_typical_document_fits_one_page(self):
		self.assertEqual(len(self.render_pdf_pages()), 1)

	def test_long_document_paginates(self):
		for item_number in range(90):
			DocumentItem.objects.create(
				document=self.document,
				description=f"Electrical supply and installation item {item_number:03d}",
				quantity=Decimal("2.00"),
				unit_price=Decimal("1250.00"),
			)
		self.document.recalculate_totals()

		page_count = len(self.render_pdf_pages())

		self.assertGreater(page_count, 1)
		self.assertLessEqual(page_count, 4)
