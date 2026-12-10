(() => {
  const form = document.querySelector(".library-dossier-form");
  if (!form) return;

  const modulesContainer = document.getElementById("new-modules");
  const moduleTemplate = document.getElementById("module-template");
  const serializedModules = document.getElementById("id_new_modules");
  const moduleOrderInput = document.getElementById("id_existing_module_order");
  const existingModuleCheckboxes = [...form.querySelectorAll('input[name="existing_modules"]')];
  let selectedModuleOrder = [];

  try {
    const initialOrder = JSON.parse(moduleOrderInput.value || "[]");
    if (Array.isArray(initialOrder)) selectedModuleOrder = initialOrder;
  } catch (error) {
    selectedModuleOrder = [];
  }

  function updateExistingModuleOrder() {
    const checkedIds = new Set(
      existingModuleCheckboxes.filter((checkbox) => checkbox.checked).map((checkbox) => Number(checkbox.value))
    );
    selectedModuleOrder = selectedModuleOrder.filter((moduleId) => checkedIds.has(moduleId));
    for (const checkbox of existingModuleCheckboxes) {
      const moduleId = Number(checkbox.value);
      if (checkbox.checked && !selectedModuleOrder.includes(moduleId)) {
        selectedModuleOrder.push(moduleId);
      }
      const number = selectedModuleOrder.indexOf(moduleId);
      checkbox.closest(".dossier-existing-module").querySelector(".dossier-existing-module-number").textContent =
        number === -1 ? "" : `${number + 1}.`;
    }
    moduleOrderInput.value = JSON.stringify(selectedModuleOrder);
  }

  function addModule(data = {}, {startEditors = false} = {}) {
    const fragment = moduleTemplate.content.cloneNode(true);
    const moduleElement = fragment.querySelector(".dossier-module-editor");
    for (const [key, value] of Object.entries(data)) {
      if (key === "function_ids") continue;
      const control = moduleElement.querySelector(`[data-module="${key}"]`);
      if (control) control.value = value;
    }
    for (const checkbox of moduleElement.querySelectorAll('[data-module="function_ids"]')) {
      checkbox.checked = (data.function_ids || []).map(Number).includes(Number(checkbox.value));
    }
    moduleElement.querySelector(".remove-module").addEventListener("click", () => {
      window.epdRichText?.remove(moduleElement);
      moduleElement.remove();
    });
    modulesContainer.append(moduleElement);
    // Modules die al bij het laden in de pagina staan, krijgt epd-editor.js zelf.
    if (startEditors) window.epdRichText?.init(moduleElement);
  }

  let initialModules = [];
  try {
    initialModules = JSON.parse(serializedModules.value || "[]");
  } catch (error) {
    const message = document.createElement("p");
    message.className = "errorlist";
    message.textContent = `De eerder ingevoerde moduleconfiguratie kon niet worden geladen: ${error.message}`;
    modulesContainer.append(message);
    form.querySelector('[type="submit"]').disabled = true;
  }
  if (Array.isArray(initialModules)) {
    for (const module of initialModules) addModule(module);
  }

  for (const checkbox of existingModuleCheckboxes) {
    checkbox.addEventListener("change", updateExistingModuleOrder);
  }
  updateExistingModuleOrder();
  document.getElementById("add-module").addEventListener("click", () => {
    addModule({}, {startEditors: true});
  });
  form.addEventListener("submit", () => {
    // Zet de TinyMCE-inhoud terug in de tekstvakken vóór het uitlezen.
    window.tinymce?.triggerSave();
    const modules = [...modulesContainer.querySelectorAll(".dossier-module-editor")].map((module) => {
      const getModuleValue = (key) => module.querySelector(`[data-module="${key}"]`).value.trim();
      return {
        title: getModuleValue("title"),
        category: getModuleValue("category"),
        description: getModuleValue("description"),
        theme: getModuleValue("theme"),
        instructions: getModuleValue("instructions"),
        function_ids: [...module.querySelectorAll('[data-module="function_ids"]:checked')].map(
          (checkbox) => Number(checkbox.value)
        ),
      };
    });
    serializedModules.value = JSON.stringify(modules);
  });
})();
