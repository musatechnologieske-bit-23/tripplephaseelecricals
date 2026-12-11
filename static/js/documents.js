(() => {
  const customerSelect = document.querySelector("#id_customer");
  const customerData = document.querySelector("#customer-data");
  if (customerSelect && customerData) {
    const customers = JSON.parse(customerData.textContent);
    const clientFields = {
      name: "#id_client_name",
      phone: "#id_client_phone",
      email: "#id_client_email",
      address: "#id_client_address",
      pin: "#id_client_pin",
    };

    customerSelect.addEventListener("change", () => {
      const customer = customers.find((entry) => String(entry.id) === customerSelect.value);
      if (!customer) return;
      Object.entries(clientFields).forEach(([key, selector]) => {
        const field = document.querySelector(selector);
        if (field) field.value = customer[key] || "";
      });
    });
  }

  const table = document.querySelector("#item-table");
  if (!table) return;

  const rows = document.querySelector("#item-rows");
  const totalForms = document.querySelector("#id_items-TOTAL_FORMS");
  const template = document.querySelector("#empty-item-row");
  const vatCheckbox = document.querySelector("#id_apply_vat");
  const vatRate = Number(table.dataset.vatRate || 0);
  const maxItems = Number(table.dataset.maxItems || 30);
  const maxFormCount = Number(table.dataset.maxFormCount || 1030);
  const form = document.querySelector("#document-form");
  const autosaveStatus = document.querySelector("#form-autosave-status");
  const itemLimitStatus = document.querySelector("#item-limit-status");
  const storageKey = `document-form:${window.location.pathname}${window.location.search}`;
  let autosaveTimer;
  let storageAvailable = true;
  const money = (cents) => (cents / 100).toLocaleString("en-KE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  function setAutosaveStatus(message) {
    autosaveStatus.textContent = message;
  }

  function saveFormState() {
    if (!storageAvailable) return;
    const values = Array.from(form.elements)
      .filter((element) => {
        return element.name
          && element.name !== "csrfmiddlewaretoken"
          && element.type !== "submit"
          && !/^items-(INITIAL|MIN|MAX)_FORMS$/.test(element.name);
      })
      .map((element) => ({
        name: element.name,
        type: element.type,
        value: element.value,
        checked: element.type === "checkbox" ? element.checked : undefined,
      }));
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(values));
      setAutosaveStatus("Changes autosaved in this browser tab.");
    } catch (error) {
      storageAvailable = false;
      setAutosaveStatus("Autosave is unavailable in this browser. Keep this page open until you save.");
      console.error("Could not autosave the document form.", error);
    }
  }

  function scheduleAutosave() {
    window.clearTimeout(autosaveTimer);
    autosaveTimer = window.setTimeout(saveFormState, 250);
  }

  function updateAddButtons() {
    const activeRows = Array.from(rows.querySelectorAll(".item-row")).filter((row) => {
      return !row.hidden && !row.querySelector('input[type="checkbox"]').checked;
    }).length;
    const atLimit = activeRows >= maxItems;
    document.querySelector("#add-item").disabled = atLimit;
    rows.querySelectorAll(".add-item-row").forEach((button) => {
      button.disabled = atLimit;
    });
    itemLimitStatus.textContent = atLimit
      ? `Maximum of ${maxItems} items reached. Remove an item to add another.`
      : `You can add up to ${maxItems} items.`;
  }

  function restoreFormState() {
    let values;
    let submitted = false;
    try {
      submitted = sessionStorage.getItem(`${storageKey}:submitted`) === "1";
      if (submitted) {
        sessionStorage.removeItem(storageKey);
        sessionStorage.removeItem(`${storageKey}:submitted`);
        return;
      }
      const saved = sessionStorage.getItem(storageKey);
      if (!saved) return;
      values = JSON.parse(saved);
      if (
        !Array.isArray(values)
        || !values.every((entry) => entry && typeof entry.name === "string" && typeof entry.type === "string")
      ) {
        throw new TypeError("Saved document form is invalid.");
      }
    } catch (error) {
      storageAvailable = false;
      setAutosaveStatus("Could not restore this tab’s saved form. Your current entries are unchanged.");
      console.error("Could not restore the document form.", error);
      return;
    }

    const savedTotalForms = Number(values.find((entry) => entry.name === totalForms.name)?.value || 0);
    const currentTotalForms = Number(totalForms.value);
    if (!Number.isInteger(savedTotalForms) || savedTotalForms < 0) {
      storageAvailable = false;
      setAutosaveStatus("Could not restore this tab’s saved form. Your current entries are unchanged.");
      console.error("Could not restore the document form: invalid saved item count.");
      return;
    }
    const restoredTotalForms = Math.max(
      currentTotalForms,
      Math.min(savedTotalForms, maxItems, maxFormCount),
    );
    while (Number(totalForms.value) < restoredTotalForms) addItemRow(null, false);
    values.forEach((entry) => {
      if (/^items-(INITIAL|MIN|MAX)_FORMS$/.test(entry.name)) return;
      const itemIndex = entry.name.match(/^items-(\d+)-/);
      if (itemIndex && Number(itemIndex[1]) >= restoredTotalForms) return;
      const controls = Array.from(form.elements).filter((control) => control.name === entry.name);
      if (!controls.length) return;
      if (entry.type === "radio") {
        const radio = controls.find((control) => control.value === entry.value);
        if (radio) radio.checked = entry.checked;
      } else if (entry.type === "checkbox") {
        controls[0].checked = entry.checked;
      } else if (entry.name === totalForms.name) {
        controls[0].value = String(restoredTotalForms);
      } else {
        controls[0].value = entry.value;
      }
    });
    rows.querySelectorAll(".item-row").forEach((row) => {
      row.hidden = Boolean(row.querySelector('input[type="checkbox"]')?.checked);
    });
    updateTotals();
    updateAddButtons();
    setAutosaveStatus(
      savedTotalForms > restoredTotalForms
        ? `Restored the first ${restoredTotalForms} items. This saved form exceeded the ${maxItems}-item limit.`
        : "Restored unsaved changes from this browser tab.",
    );
  }

  function updateTotals() {
    let subtotalCents = 0;
    rows.querySelectorAll(".item-row").forEach((row) => {
      if (row.hidden || row.querySelector('input[type="checkbox"]').checked) return;
      const quantity = Number(row.querySelector(".quantity-input").value || 0);
      const price = Number(row.querySelector(".price-input").value || 0);
      const lineCents = Math.round(quantity * price * 100);
      row.querySelector(".line-total").textContent = money(lineCents);
      subtotalCents += lineCents;
    });
    const vatCents = vatCheckbox.checked ? Math.round(subtotalCents * vatRate / 100) : 0;
    document.querySelector("#subtotal-preview").textContent = money(subtotalCents);
    document.querySelector("#vat-preview").textContent = money(vatCents);
    document.querySelector("#vat-preview-row").hidden = !vatCheckbox.checked;
    document.querySelector("#total-preview").textContent = money(subtotalCents + vatCents);
  }

  function addItemRow(afterRow = null, persist = true) {
    const activeRows = Array.from(rows.querySelectorAll(".item-row")).filter((row) => {
      return !row.hidden && !row.querySelector('input[type="checkbox"]').checked;
    }).length;
    if (activeRows >= maxItems || Number(totalForms.value) >= maxFormCount) {
      updateAddButtons();
      return;
    }
    const formIndex = Number(totalForms.value);
    const newRow = template.innerHTML.replaceAll("__prefix__", formIndex);
    if (afterRow) {
      afterRow.insertAdjacentHTML("afterend", newRow);
    } else {
      rows.insertAdjacentHTML("beforeend", newRow);
    }
    totalForms.value = formIndex + 1;
    updateTotals();
    updateAddButtons();
    if (persist) scheduleAutosave();
  }

  form.addEventListener("input", scheduleAutosave);
  form.addEventListener("change", scheduleAutosave);
  form.addEventListener("submit", () => {
    window.clearTimeout(autosaveTimer);
    saveFormState();
    if (storageAvailable) {
      try {
        sessionStorage.setItem(`${storageKey}:submitted`, "1");
      } catch (error) {
        storageAvailable = false;
        console.error("Could not mark the document form as submitted.", error);
      }
    }
  });
  window.addEventListener("pagehide", saveFormState);
  rows.addEventListener("input", updateTotals);
  rows.addEventListener("change", (event) => {
    if (event.target.matches('input[type="checkbox"]')) {
      event.target.closest(".item-row").hidden = event.target.checked;
    }
    updateTotals();
    updateAddButtons();
  });
  rows.addEventListener("click", (event) => {
    const addButton = event.target.closest(".add-item-row");
    if (addButton) addItemRow(addButton.closest(".item-row"));
  });
  vatCheckbox.addEventListener("change", updateTotals);
  document.querySelector("#add-item").addEventListener("click", () => addItemRow());
  restoreFormState();
  updateTotals();
  updateAddButtons();
})();
