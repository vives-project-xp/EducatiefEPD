(() => {
  // Eén funnel voor zowel de onderdeelpagina (post naar de server) als het
  // dossiersjabloonformulier ( verzamel per module via onAdd/onRemove).
  function mountFunctionPicker(root, config = {}) {
    const {onAdd = null, onRemove = null, attachedIds = () => new Set()} = config;
    const picker = root.querySelector("[data-function-picker]");
    const pickerButton = root.querySelector("[data-open-function-picker]");
    const search = root.querySelector("[data-function-search]");
    const options = [...root.querySelectorAll("[data-function-option]")];
    const addButton = root.querySelector("[data-add-functions]");
    const removeDialog = root.querySelector("[data-remove-function-dialog]");
    let removeForm = null;
    let removeTarget = null;

    function updatePicker() {
      const query = search.value.trim().toLocaleLowerCase();
      const attached = attachedIds();
      let visible = 0;
      options.forEach((option) => {
        const matches =
          option.dataset.title.toLocaleLowerCase().includes(query) &&
          !attached.has(Number(option.querySelector("input").value));
        option.hidden = !matches;
        if (matches) visible += 1;
      });
      root.querySelector("[data-no-function-results]").hidden = visible > 0;
      addButton.disabled = !options.some((option) => option.querySelector("input").checked);
    }

    pickerButton?.addEventListener("click", () => {
      picker.showModal();
      search.focus();
      updatePicker();
    });
    search?.addEventListener("input", updatePicker);
    options.forEach((option) => option.addEventListener("change", updatePicker));
    picker?.addEventListener("close", () => pickerButton?.focus());
    picker?.querySelector("form")?.addEventListener("submit", (event) => {
      // "Annuleren" met formmethod="dialog" mag nooit als toevoegen gelden.
      if (event.submitter?.getAttribute("formmethod") === "dialog") return;
      if (onAdd) {
        event.preventDefault();
        options.forEach((option) => {
          const input = option.querySelector("input");
          if (!input.checked) return;
          input.checked = false;
          onAdd(option);
        });
        picker.close();
        return;
      }
      addButton.disabled = true;
      addButton.textContent = "Bezig...";
    });

    function bindRemoveButton(button) {
      button.addEventListener("click", () => {
        if (onRemove) {
          removeTarget = button;
        } else {
          removeForm = button.closest("form");
        }
        removeDialog.querySelector("[data-remove-title]").textContent = button.dataset.title;
        removeDialog.showModal();
      });
    }

    root.querySelectorAll("[data-remove-function]").forEach(bindRemoveButton);
    removeDialog?.addEventListener("close", () => {
      if (removeDialog.returnValue === "confirm") {
        if (onRemove && removeTarget) onRemove(removeTarget);
        else if (removeForm) removeForm.submit();
      }
      removeForm = null;
      removeTarget = null;
    });

    return {bindRemoveButton};
  }

  window.epdFunctionPicker = {mount: mountFunctionPicker};

  const detailRoot = document.querySelector("[data-library-detail]");
  if (detailRoot) mountFunctionPicker(detailRoot, {});
})();
