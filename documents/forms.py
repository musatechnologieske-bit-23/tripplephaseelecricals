from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from .models import Customer, Document, DocumentItem


class DocumentForm(forms.ModelForm):
    payment_terms = forms.ChoiceField(
        choices=Document.PaymentTerms.choices,
        required=False,
        initial=Document.PaymentTerms.CASH,
        widget=forms.RadioSelect(attrs={"class": "payment-term-choice"}),
    )

    class Meta:
        model = Document
        fields = (
            "doc_type",
            "invoice_number",
            "lpo_number",
            "issue_date",
            "valid_until",
            "due_date",
            "customer",
            "client_name",
            "client_phone",
            "client_email",
            "client_address",
            "client_pin",
            "notes",
            "payment_terms",
            "apply_vat",
        )
        widgets = {
            "doc_type": forms.Select(attrs={"class": "field-input"}),
            "invoice_number": forms.TextInput(attrs={"class": "field-input"}),
            "lpo_number": forms.TextInput(attrs={"class": "field-input"}),
            "issue_date": forms.DateInput(attrs={"type": "date", "class": "field-input"}),
            "valid_until": forms.DateInput(attrs={"type": "date", "class": "field-input"}),
            "due_date": forms.DateInput(attrs={"type": "date", "class": "field-input"}),
            "customer": forms.Select(attrs={"class": "field-input"}),
            "client_name": forms.TextInput(attrs={"class": "field-input", "autocomplete": "organization"}),
            "client_phone": forms.TextInput(attrs={"class": "field-input", "autocomplete": "tel"}),
            "client_email": forms.EmailInput(attrs={"class": "field-input", "autocomplete": "email"}),
            "client_address": forms.Textarea(attrs={"class": "field-input", "rows": 3}),
            "client_pin": forms.TextInput(attrs={"class": "field-input"}),
            "notes": forms.Textarea(attrs={"class": "field-input", "rows": 3}),
            "payment_terms": forms.RadioSelect(attrs={"class": "payment-term-choice"}),
            "apply_vat": forms.CheckboxInput(attrs={"class": "vat-toggle"}),
        }
        labels = {
            "doc_type": "Document type",
            "invoice_number": "Invoice number",
            "lpo_number": "LPO number",
            "issue_date": "Issue date",
            "valid_until": "Valid until",
            "due_date": "Due date",
            "client_pin": "Client KRA PIN",
            "payment_terms": "Payment term",
            "apply_vat": "Apply VAT",
        }


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = ("name", "phone", "email", "address", "pin")
        widgets = {
            "name": forms.TextInput(attrs={"class": "field-input", "autocomplete": "organization"}),
            "phone": forms.TextInput(attrs={"class": "field-input", "autocomplete": "tel"}),
            "email": forms.EmailInput(attrs={"class": "field-input", "autocomplete": "email"}),
            "address": forms.Textarea(attrs={"class": "field-input", "rows": 3}),
            "pin": forms.TextInput(attrs={"class": "field-input"}),
        }
        labels = {"pin": "Customer KRA PIN"}


class DocumentItemForm(forms.ModelForm):
    class Meta:
        model = DocumentItem
        fields = ("description", "quantity", "unit_price")
        widgets = {
            "description": forms.Textarea(attrs={"class": "item-input", "placeholder": "Description", "rows": 2}),
            "quantity": forms.NumberInput(attrs={"class": "item-input quantity-input", "min": "0.01", "step": "0.01"}),
            "unit_price": forms.NumberInput(attrs={"class": "item-input price-input", "min": "0", "step": "0.01"}),
        }


class DocumentItemFormSetBase(BaseInlineFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields["DELETE"].widget.attrs["class"] = "item-delete-checkbox"


DocumentItemFormSet = inlineformset_factory(
    Document,
    DocumentItem,
    form=DocumentItemForm,
    formset=DocumentItemFormSetBase,
    extra=1,
    can_delete=True,
    min_num=1,
    validate_min=True,
    max_num=30,
    validate_max=True,
)
