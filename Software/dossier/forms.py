import json
from uuid import uuid4

from django import forms
from django.utils.text import slugify
from django.core.files.uploadedfile import UploadedFile
from django.core.exceptions import ValidationError

from .matrix import blank, convert_base_values, empty_values, fingerprint, legacy_definition, normalize_definition
from .widgets import PatientImageInput
from .services import clean_html
from .user_display import user_display_label

from .models import (
    Assignment, Case, Education, FunctionDefinition, LibraryTemplate,
    LibraryDossier, Patient, TeachingGroup,
)


def split_lines(value):
    return [line.strip() for line in value.splitlines() if line.strip()]


def rich_text_widget(rows=4):
    """Tekstvak dat epd-editor.js als TinyMCE-editor toont (class "rich")."""
    return forms.Textarea(attrs={"rows": rows, "class": "rich"})


class RichTextCleanMixin:
    """Saneert de HTML van de velden in `rich_text_fields` bij het valideren."""

    rich_text_fields = ()

    def clean(self):
        cleaned = super().clean()
        for name in self.rich_text_fields:
            if isinstance(cleaned.get(name), str):
                cleaned[name] = clean_html(cleaned[name])
        return cleaned


class PatientForm(forms.ModelForm):
    class Meta:
        model = Patient
        fields = ["name", "birth_date", "gender", "image"]
        labels = {
            "name": "Naam patiënt", "birth_date": "Geboortedatum", "gender": "Geslacht",
            "image": "Patiëntafbeelding",
        }
        widgets = {
            "birth_date": forms.DateInput(attrs={"type": "date"}),
            "image": PatientImageInput(attrs={"accept": "image/*"}),
        }

    def save(self, commit=True):
        patient = super().save(commit=False)
        if not patient.reference:
            patient.reference = f"AUTO-{uuid4().hex}"
        if commit:
            patient.save()
            self.save_m2m()
        return patient

    def clean_image(self):
        upload = self.cleaned_data.get("image")
        if isinstance(upload, UploadedFile) and upload.size > 10 * 1024 * 1024:
            raise forms.ValidationError("De foto mag maximaal 10 MB groot zijn.")
        return upload


class CaseForm(RichTextCleanMixin, forms.ModelForm):
    rich_text_fields = ("introduction",)

    class Meta:
        model = Case
        fields = ["title", "education", "course", "introduction"]
        labels = {
            "title": "Titel van de casus", "education": "Opleiding",
            "course": "Opleidingsonderdeel",
            "introduction": "Casusinformatie",
        }
        help_texts = {
            "introduction": (
                "Kies zelf wat studenten bij de start van de casus lezen, bijvoorbeeld "
                "de context van de patiënt, een inleiding en de leerdoelen."
            ),
        }
        widgets = {"introduction": rich_text_widget(rows=12)}


class AssignmentForm(forms.ModelForm):
    class Meta:
        model = Assignment
        fields = ["phase", "title", "content", "position"]
        labels = {
            "phase": "Fase", "title": "Titel",
            "content": "Beschrijving", "position": "Nummer",
        }
        widgets = {
            "title": forms.TextInput(attrs={
                "placeholder": "Geef hier een titel aan je opdracht"
                }),
            "content": forms.Textarea(attrs={
                "class": "rich",
                "placeholder": "Schrijf hier de beschrijving of instructies van de opdracht"
                })
            }

    def clean_content(self):
        return clean_html(self.cleaned_data.get("content") or "")


class LibraryTemplateForm(RichTextCleanMixin, forms.ModelForm):
    rich_text_fields = ("description", "instructions")

    class Meta:
        model = LibraryTemplate
        fields = ["title", "description", "category", "education", "theme", "instructions"]
        labels = {
            "title": "Naam", "description": "Beschrijving", "category": "Categorie",
            "education": "Opleiding", "theme": "Thema", "instructions": "Instructies",
        }
        widgets = {
            "description": rich_text_widget(rows=3),
            "instructions": rich_text_widget(),
        }


class LibraryDossierForm(RichTextCleanMixin, forms.ModelForm):
    rich_text_fields = ("description",)

    existing_modules = forms.ModelMultipleChoiceField(
        label="Bestaande bibliotheekonderdelen",
        queryset=LibraryTemplate.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    existing_module_order = forms.CharField(
        required=False,
        widget=forms.HiddenInput,
    )
    new_modules = forms.CharField(
        label="Nieuwe modules",
        required=False,
        widget=forms.HiddenInput,
    )

    class Meta:
        model = LibraryDossier
        fields = ["title", "description", "education"]
        labels = {
            "title": "Naam van het dossier", "description": "Beschrijving",
            "education": "Opleiding",
        }
        widgets = {"description": rich_text_widget(rows=3)}

    def __init__(
        self, *args, education_queryset=None, module_queryset=None, **kwargs
    ):
        super().__init__(*args, **kwargs)
        if education_queryset is not None:
            self.fields["education"].queryset = education_queryset
        self.fields["existing_modules"].queryset = (
            module_queryset
            if module_queryset is not None
            else LibraryTemplate.objects.filter(status=LibraryTemplate.Status.ACTIVE)
        )
        if self.instance.pk:
            self.fields["existing_modules"].initial = self.instance.modules.filter(
                pk__in=self.fields["existing_modules"].queryset.values("pk")
            )
            module_ids = self.instance.module_entries.filter(
                template__in=self.fields["existing_modules"].queryset
            ).order_by("position", "id").values_list("template_id", flat=True)
            self.initial["existing_module_order"] = json.dumps(list(module_ids))
        if not self.is_bound:
            self.initial["new_modules"] = "[]"

    def clean(self):
        cleaned = super().clean()
        raw_modules = cleaned.get("new_modules", "[]")
        try:
            new_modules = json.loads(raw_modules or "[]")
        except json.JSONDecodeError:
            self.add_error("new_modules", "De ingevoerde nieuwe modules zijn ongeldig.")
            new_modules = []
        if not isinstance(new_modules, list):
            self.add_error("new_modules", "De nieuwe modules moeten een lijst vormen.")
            new_modules = []
        existing_modules = list(cleaned.get("existing_modules", []))
        raw_module_order = cleaned.get("existing_module_order", "")
        try:
            module_order = json.loads(raw_module_order or "[]")
        except json.JSONDecodeError:
            self.add_error("existing_module_order", "De volgorde van de modules is ongeldig.")
            module_order = []
        if (
            not isinstance(module_order, list)
            or any(type(module_id) is not int or module_id < 1 for module_id in module_order)
            or len(module_order) != len(set(module_order))
            or set(module_order) != {module.id for module in existing_modules}
        ):
            if raw_module_order:
                self.add_error(
                    "existing_module_order",
                    "Selecteer de bestaande modules opnieuw in de gewenste volgorde.",
                )
            module_order = [module.id for module in existing_modules]
        modules_by_id = {module.id: module for module in existing_modules}
        existing_modules = [modules_by_id[module_id] for module_id in module_order]
        cleaned["existing_modules"] = existing_modules
        cleaned["existing_module_order"] = module_order
        active_function_ids = set(
            FunctionDefinition.objects.filter(deleted_at__isnull=True).values_list("id", flat=True)
        )
        existing_titles = {module.title.casefold() for module in existing_modules}
        validated_modules = []
        titles = set()
        for index, module in enumerate(new_modules):
            if not isinstance(module, dict):
                self.add_error("new_modules", f"Module {index + 1} is ongeldig.")
                continue
            title = module.get("title", "").strip() if isinstance(module.get("title"), str) else ""
            category = module.get("category")
            if not title or len(title) > 180:
                self.add_error(
                    "new_modules", f"Geef module {index + 1} een naam van maximaal 180 tekens."
                )
                continue
            if title.casefold() in titles:
                self.add_error("new_modules", f"De modulenaam '{title}' komt meerdere keren voor.")
                continue
            titles.add(title.casefold())
            if title.casefold() in existing_titles:
                self.add_error(
                    "new_modules",
                    f"'{title}' is al geselecteerd als bibliotheekonderdeel.",
                )
                continue
            if category not in LibraryTemplate.Category.values:
                self.add_error("new_modules", f"Module '{title}' heeft een ongeldig type.")
                continue
            function_ids = module.get("function_ids", [])
            if not isinstance(function_ids, list) or any(
                type(function_id) is not int or function_id < 1 for function_id in function_ids
            ):
                self.add_error("new_modules", f"De functies van '{title}' zijn ongeldig.")
                continue
            if len(function_ids) != len(set(function_ids)):
                self.add_error("new_modules", f"Selecteer '{title}' geen functie twee keer.")
                continue
            unknown_ids = [
                function_id for function_id in function_ids if function_id not in active_function_ids
            ]
            if unknown_ids:
                self.add_error(
                    "new_modules",
                    f"Kies voor '{title}' alleen bestaande, niet-verwijderde functies.",
                )
                continue
            validated_modules.append({
                "title": title,
                "category": category,
                "description": clean_html(module.get("description", ""))
                if isinstance(module.get("description", ""), str) else "",
                "theme": module.get("theme", "")[:120]
                if isinstance(module.get("theme", ""), str) else "",
                "instructions": clean_html(module.get("instructions", ""))
                if isinstance(module.get("instructions", ""), str) else "",
                "function_ids": function_ids,
            })
        if not cleaned.get("existing_modules") and not validated_modules:
            self.add_error(
                "existing_modules",
                "Selecteer minstens één bestaand onderdeel of maak minstens één nieuwe module.",
            )
        cleaned["new_modules"] = validated_modules
        return cleaned


class EducationForm(forms.ModelForm):
    class Meta:
        model = Education
        fields = ["name", "slug"]
        labels = {"name": "Naam", "slug": "Korte code"}


class TeachingGroupForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["teacher"].label_from_instance = user_display_label

    class Meta:
        model = TeachingGroup
        fields = ["name", "education", "teacher"]
        labels = {"name": "Groepsnaam", "education": "Opleiding", "teacher": "Docent"}

    def clean(self):
        cleaned_data = super().clean()
        education = cleaned_data.get("education")
        if self.instance.pk and education and education.pk != self.instance.education_id:
            if self.instance.cases.exclude(education=education).exists():
                self.add_error(
                    "education",
                    "Wijzig de opleiding pas nadat alle gekoppelde casussen bij deze opleiding horen.",
                )
            if self.instance.members.filter(
                epd_profile__education__isnull=False
            ).exclude(epd_profile__education=education).exists():
                self.add_error(
                    "education",
                    "Verwijder eerst studenten van een andere opleiding uit deze lesgroep.",
                )
        return cleaned_data


class ReviewForm(forms.Form):
    # Lege eerste keuze: een beoordeling moet bewust gekozen worden, zodat
    # niemand per ongeluk "Goedgekeurd" bewaart.
    status = forms.ChoiceField(
        label="Beoordeling",
        choices=[
            ("", "— Kies beoordeling —"),
            ("approved", "Goedgekeurd"),
            ("resubmit", "Opnieuw inleveren"),
        ],
        error_messages={"required": "Kies een beoordeling."},
    )

    def clean_feedback(self):
        return clean_html(self.cleaned_data.get("feedback") or "")
    feedback = forms.CharField(
        label="Feedback", required=False, widget=forms.Textarea(attrs={"rows": 3, "class": "js-tinymce"})
    )


class ModuleFeedbackForm(forms.Form):
    feedback = forms.CharField(
        label="Feedback bij deze registratie",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "class": "js-tinymce"}),
    )
    revision_requested = forms.BooleanField(
        label="Student moet deze registratie aanpassen",
        required=False,
    )


class FinalFeedbackForm(forms.Form):
    final_feedback = forms.CharField(
        label="Algemene feedback",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "class": "js-tinymce"}),
    )
