const RICH_TEXT_SELECTOR = 'textarea.rich, .dynamic-field textarea, .answer-form textarea, .js-tinymce';
// Afbeeldingen worden als base64 in de tekst bewaard. Het volledige formulier mag
// standaard maximaal 2,5 MB zijn (Django), daarom een grens per afbeelding.
const MAX_IMAGE_BYTES = 2 * 1024 * 1024;

const richTextConfig = {
  license_key: 'gpl',
  base_url: '/static/tinymce',
  suffix: '.min',
  menubar: false,
  statusbar: false,
  promotion: false,
  resize: true,
  min_height: 240,
  max_height: 380,
  plugins: 'lists link table image autoresize',
  autoresize_bottom_margin: 10,
  toolbar: 'undo redo | blocks bold italic underline forecolor backcolor bullist numlist image | importdocx exportdocx newdocument',
  color_cols: 5,
  // Eén afbeeldingknop: het venster van TinyMCE met een tabblad "Upload" (en alt-tekst).
  image_uploadtab: true,
  images_file_types: 'jpeg,jpg,png,gif,webp',
  images_upload_handler: (blobInfo) => new Promise((resolve, reject) => {
    const blob = blobInfo.blob();
    if (blob.size > MAX_IMAGE_BYTES) {
      reject({message: 'De afbeelding is te groot (maximaal 1,5 MB).', remove: true});
      return;
    }
    resolve(`data:${blob.type};base64,${blobInfo.base64()}`);
  }),
  setup(editor) {
    editor.on('change input', () => {
      const target = editor.getElement();
      target?.dispatchEvent(new Event('epd:dirty', {bubbles: true}));
    });
    editor.ui.registry.addButton('importdocx', {
      text: 'Import Word', onAction: () => importDocx(editor),
    });
    editor.ui.registry.addButton('exportdocx', {
      text: 'Export Word', onAction: () => exportDocx(editor),
    });
  },
};

// Voor tekstvakken die pas later in de pagina komen (bv. nieuwe modules in het
// dossiersjabloonformulier).
window.epdRichText = {
  init(root) {
    if (typeof tinymce === 'undefined' || !root) return;
    root.querySelectorAll('textarea.rich').forEach((target) => {
      if (!tinymce.get(target.id)) tinymce.init({...richTextConfig, target});
    });
  },
  remove(root) {
    if (typeof tinymce === 'undefined' || !root) return;
    tinymce.get().filter((editor) => root.contains(editor.getElement()))
      .forEach((editor) => editor.remove());
  },
};

document.addEventListener('DOMContentLoaded', () => {
  const browser = document.defaultView;
  const navigation = document.querySelector('.form-navigation');

  if (navigation) {
    const selectForm = (key) => {
      const buttons = [...navigation.querySelectorAll('[data-form-nav]')];
      if (!buttons.some((item) => item.dataset.formNav === key)) return;
      buttons.forEach((item) => {
        item.classList.toggle('is-active', item.dataset.formNav === key);
        item.setAttribute('aria-pressed', item.dataset.formNav === key ? 'true' : 'false');
      });
      document.querySelectorAll('[data-function-form]').forEach((form) => {
        form.hidden = form.dataset.functionForm !== key;
      });
      document.querySelectorAll('[name="form"]').forEach((input) => {
        input.value = key;
      });
    };

    navigation.addEventListener('click', (event) => {
      const button = event.target.closest('[data-form-nav]');
      if (!button) return;
      const key = button.dataset.formNav;
      const url = new URL(browser.location.href);
      url.searchParams.set('form', key);
      browser.history.pushState({}, '', url);
      selectForm(key);
    });

    browser.addEventListener('popstate', () => {
      const firstForm = navigation.querySelector('[data-form-nav]');
      const key = new URL(browser.location.href).searchParams.get('form')
        || (firstForm && firstForm.dataset.formNav);
      if (key) selectForm(key);
    });
  }

  if (typeof tinymce !== 'undefined') {
    tinymce.init({...richTextConfig, selector: RICH_TEXT_SELECTOR});
  }

  // Zijbalk van het dossier: elk onderdeel klapt los open of dicht; andere
  // opengeklapte onderdelen blijven open, ook na het openen van een functie
  // (bewaard per dossier in sessionStorage).
  const navToggles = [...document.querySelectorAll('[data-nav-toggle]')]
    .filter((button) => !button.dataset.navUrl);
  const navStorageKey = `epd-open-nav:${browser.location.pathname}`;
  const readOpenNav = () => {
    try { return new Set(JSON.parse(sessionStorage.getItem(navStorageKey) || '[]')); }
    catch (_) { return new Set(); }
  };
  const saveOpenNav = () => {
    const open = navToggles
      .filter((item) => item.getAttribute('aria-expanded') === 'true')
      .map((item) => item.getAttribute('aria-controls'));
    try { sessionStorage.setItem(navStorageKey, JSON.stringify(open)); } catch (_) {}
  };
  const setNavOpen = (button, open) => {
    button.setAttribute('aria-expanded', open ? 'true' : 'false');
    const panel = document.getElementById(button.getAttribute('aria-controls'));
    if (panel) panel.hidden = !open;
  };
  const rememberedNav = readOpenNav();
  navToggles.forEach((button) => {
    if (rememberedNav.has(button.getAttribute('aria-controls'))) setNavOpen(button, true);
  });
  if (navToggles.length) saveOpenNav();

  document.querySelectorAll('[data-nav-toggle]').forEach((button) => {
    button.addEventListener('click', () => {
      if (button.dataset.navUrl) {
        browser.location.href = button.dataset.navUrl;
        return;
      }
      setNavOpen(button, button.getAttribute('aria-expanded') !== 'true');
      saveOpenNav();
    });
  });

});

document.addEventListener("click", function (event) {
  const button = event.target.closest(".button-copy-answer");
  if (!button) return;

  const reviewField = button.closest(".review-field");
  const feedback = reviewField?.querySelector("textarea");
  const answerElement = button.closest("article")?.querySelector(".student-answer[data-current-answer]");

  if (!feedback || !answerElement) return;

  // The student's answer is already rendered (and sanitised) in the card; copy it as-is.
  const answer = answerElement.innerHTML;

  // Update TinyMCE if it manages this textarea, otherwise the raw field.
  const editor = typeof tinymce !== "undefined" ? tinymce.get(feedback.id) : null;
  const current = editor ? editor.getContent({ format: "text" }) : feedback.value;
  const hasMedia = editor ? /<img/i.test(editor.getContent()) : false;
  if ((current.trim() || hasMedia) &&
      !window.confirm("Het feedbackveld bevat al tekst. Wil je die vervangen door het antwoord van de student?")) {
    return;
  }
  if (editor) {
    editor.setContent(answer);
    editor.save();
    editor.focus();
  } else {
    feedback.value = answer;
    feedback.focus();
  }
});

function importDocx(editor) {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.docx';
  input.onchange = async () => {
    if (!input.files[0]) return;
    const body = new FormData();
    body.append('file', input.files[0]);
    body.append('csrfmiddlewaretoken', document.querySelector('[name=csrfmiddlewaretoken]').value);
    const response = await fetch('/import/docx/', { method: 'POST', body });
    let data = {};
    try { data = await response.json(); } catch (e) {}
    if (!response.ok) return alert(data.error || `Import mislukt (HTTP ${response.status}).`);
    editor.insertContent(data.html);
  };
  input.click();
}

function exportDocx(editor) {
  editor.windowManager.open({
    title: 'Exporteer naar Word',
    body: {
      type: 'panel',
      items: [{
        type: 'input',
        name: 'filename',
        label: 'Bestandsnaam',
        placeholder: 'bijvoorbeeld: zorgplan-mia',
      }],
    },
    initialData: { filename: 'dossier' },
    buttons: [
      { type: 'cancel', text: 'Annuleren' },
      { type: 'submit', text: 'Downloaden', buttonType: 'primary' },
    ],
    onSubmit: async (dialog) => {
      const filename = dialog.getData().filename;
      dialog.close();
      const body = new FormData();
      body.append('html', editor.getContent());
      body.append('filename', filename);
      body.append('csrfmiddlewaretoken',
        document.querySelector('[name=csrfmiddlewaretoken]').value);
      const response = await fetch('/export/docx/', { method: 'POST', body });
      if (!response.ok) return alert(`Export mislukt (HTTP ${response.status}).`);
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = (filename.trim() || 'dossier') + '.docx';
      link.click();
      URL.revokeObjectURL(link.href);
    },
  });
}
// Beoordelingspagina: alle modules van het patiëntendossier in één keer open-/dichtklappen.
document.addEventListener("click", function (event) {
  const button = event.target.closest("[data-toggle-modules]");
  if (!button) return;
  const details = [...button.closest("section").querySelectorAll("details.response-detail")];
  const open = !details.every(item => item.open);
  details.forEach(item => { item.open = open; });
  button.textContent = open ? "Alles dichtklappen" : "Alles openklappen";
});
// Na het bewaren van feedback bij een registratie keert de pagina terug naar #registratie-<id>: die openklappen.
function openModuleFromHash() {
  if (!location.hash.startsWith("#registratie-")) return;
  const target = document.getElementById(location.hash.slice(1));
  if (target && target.matches("details.response-detail")) {
    target.open = true;
    target.scrollIntoView();
  }
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", openModuleFromHash);
else openModuleFromHash();
window.addEventListener("hashchange", openModuleFromHash);
