from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from core.admin import CentreAdminMixin, etat_actif, oui_non, pastille

from .models import (
    EtapeParcours,
    ModificationQuota,
    Parcours,
    ParcoursVersion,
    QuotaParcours,
)
from .quotas import enregistrer_quota, supprimer_quota


@admin.register(Parcours)
class ParcoursAdmin(CentreAdminMixin, admin.ModelAdmin):
    aide_liste = ("Un parcours = un bouton de la borne (Médecin, Dentiste…) : la lettre des tickets (M 001) et le "
                  "chemin du patient (Accueil → Infirmerie → Médecin). Pour ajouter un service à la borne ou l'en "
                  "retirer : onglet « Borne » de l'application, ou « À la borne ? » à la création du service. Ici : réglages avancés (ordre, "
                  "places limitées du dentiste ; le chemin se change avec « Modifier le chemin », sur la fiche du parcours).")
    list_display = ("libelle_borne", "prefixe", "centre", "chemin", "ordre_affichage", "a_la_borne", "quota",
                    "etat")
    list_display_links = ("libelle_borne",)

    @admin.display(description="À la borne", ordering="visible_borne")
    def a_la_borne(self, obj):
        if not obj.visible_borne:
            return pastille("Non", "neutre")
        return pastille("Accueil seulement", "attention") if obj.reserve_accueil else pastille("Oui", "ok")

    @admin.display(description="Quota", ordering="soumis_quota")
    def quota(self, obj):
        return oui_non(obj.soumis_quota)

    @admin.display(description="État", ordering="actif")
    def etat(self, obj):
        return etat_actif(obj.actif)

    list_filter = ("centre", "visible_borne", "soumis_quota", "actif")
    search_fields = ("code", "libelle_borne")
    fieldsets = (
        (None, {"fields": ("centre", "libelle_borne", "prefixe", "chemin_du_patient", "visible_borne", "actif")}),
        ("Places limitées", {"fields": ("soumis_quota",),
                             "description": "Pour le dentiste : nombre de patients par demi-journée (onglet Réglages)."}),
        ("Avancé", {"fields": ("code", "ordre_affichage", "reserve_accueil"), "classes": ("collapse",)}),
    )
    list_select_related = ("centre",)
    actions = ("creer_brouillon",)

    def has_add_permission(self, request):
        # Un bouton de la borne se crée à partir d'un service (page Borne, ou
        # « À la borne ? » à la création du service), jamais seul (30/11/2026).
        return False

    @admin.display(description="Chemin du patient")
    def chemin(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html

        from .simple import circuit

        return format_html('{} <a class="action-ligne" href="{}">Modifier le chemin</a>',
                           circuit(obj) or "— (pas encore publié)",
                           reverse("admin:parcours_parcours_chemin", args=[obj.pk]))

    readonly_fields = ("chemin_du_patient",)

    @admin.display(description="Chemin du patient")
    def chemin_du_patient(self, obj):
        return self.chemin(obj) if obj is not None and obj.pk else "—"

    def get_urls(self):
        from django.urls import path

        return [
            path("<int:parcours_id>/chemin/", self.admin_site.admin_view(self.chemin_view),
                 name="parcours_parcours_chemin"),
            *super().get_urls(),
        ]

    def chemin_view(self, request, parcours_id):
        """Éditeur du chemin du patient (01/12/2026) : nouvelle version publiée d'un clic."""
        from django.core.exceptions import PermissionDenied, ValidationError
        from django.shortcuts import get_object_or_404, redirect
        from django.template.response import TemplateResponse
        from django.urls import reverse

        from centres.models import Service
        from core.requetes import entier

        from .simple import circuit, lignes_editeur_chemin, publier_nouveau_chemin

        parcours = get_object_or_404(self.get_queryset(request), pk=parcours_id)
        if not self.has_change_permission(request, parcours):
            raise PermissionDenied
        if request.method == "POST":
            try:
                publier_nouveau_chemin(parcours, [entier(v) for v in request.POST.getlist("etape")], request.user)
            except ValidationError as erreur:
                messages.error(request, " ".join(erreur.messages))
            else:
                messages.success(request, f"Nouveau chemin de « {parcours.libelle_borne} » : {circuit(parcours)}. "
                                          "Les tickets déjà émis gardent leur chemin.")
                return redirect(reverse("admin:parcours_parcours_change", args=[parcours.pk]))
        return TemplateResponse(request, "admin/parcours/parcours/chemin.html", {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": f"Chemin du patient · {parcours.libelle_borne}",
            "parcours": parcours,
            "circuit": circuit(parcours),
            "lignes_chemin": lignes_editeur_chemin(parcours),
            "services_de_soins": Service.objects.filter(centre=parcours.centre, actif=True, est_accueil=False,
                                                        est_pharmacie=False).order_by("ordre", "nom"),
        })

    @admin.action(description="Créer un brouillon (nouvelle version)", permissions=["change"])
    def creer_brouillon(self, request, queryset):
        for parcours in queryset:
            brouillon = parcours.creer_brouillon()
            messages.info(
                request,
                f"{parcours} : brouillon v{brouillon.numero} prêt à modifier.",
            )


class EtapesFormSet(forms.BaseInlineFormSet):
    """Version publiée modifiée par l'administrateur de la plateforme : les règles Trello restent (01/12/2026)."""

    def clean(self):
        super().clean()
        if self.instance is None or self.instance.modifiable:
            return
        etapes = sorted(
            (f.cleaned_data for f in self.forms
             if f.cleaned_data and not f.cleaned_data.get("DELETE") and f.cleaned_data.get("service")),
            key=lambda d: d.get("ordre") or 0,
        )
        if len(etapes) < 2:   # l'accueil seul ne suffit pas (audit du 02/12/2026)
            raise ValidationError("Le chemin doit garder au moins l'accueil et un service.")
        if not etapes[0]["service"].est_accueil:
            raise ValidationError("La première étape doit rester l'accueil.")
        services = [d["service"].pk for d in etapes]
        if len(set(services)) != len(services):
            raise ValidationError("Un même service ne peut pas apparaître deux fois dans le chemin.")


class EtapeParcoursInline(admin.TabularInline):
    model = EtapeParcours
    extra = 0
    formset = EtapesFormSet

    def _modifiable(self, obj, request=None):
        # Version publiée : modifiable par l'administrateur de la plateforme seulement (01/12/2026).
        if obj is not None and not obj.modifiable and request is not None:
            from centres.access import est_administrateur_central

            return est_administrateur_central(request.user)
        return obj is not None and obj.modifiable

    def has_add_permission(self, request, obj=None):
        return self._modifiable(obj, request) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return self._modifiable(obj, request) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._modifiable(obj, request) and super().has_delete_permission(request, obj)


@admin.register(ParcoursVersion)
class ParcoursVersionAdmin(CentreAdminMixin, admin.ModelAdmin):
    chemin_centre = "parcours__centre"

    aide_liste = ("Versions des parcours : une version publiée ne change plus (les tickets déjà émis la gardent). "
                  "On modifie un brouillon, puis on le publie.")
    list_display = ("parcours", "numero", "etat", "date_publication", "publiee_par")

    @admin.display(description="Statut", ordering="statut")
    def etat(self, obj):
        genre = {"PUBLIEE": "ok", "BROUILLON": "attention"}.get(obj.statut, "neutre")
        return pastille(obj.get_statut_display(), genre)

    list_filter = ("statut", "parcours__centre")
    list_select_related = ("parcours", "parcours__centre", "publiee_par")
    readonly_fields = (
        "parcours",
        "numero",
        "statut",
        "date_creation",
        "date_publication",
        "publiee_par",
    )
    inlines = (EtapeParcoursInline,)

    def save_formset(self, request, form, formset, change):
        # Étapes d'une version publiée : l'administrateur de la plateforme peut les
        # modifier (01/12/2026) ; les tickets qui l'utilisent suivent le nouveau chemin.
        from centres.access import est_administrateur_central

        if formset.model is not EtapeParcours or not est_administrateur_central(request.user):
            return super().save_formset(request, form, formset, change)
        instances = formset.save(commit=False)
        for etape in formset.deleted_objects:
            etape._autorise_plateforme = True
            etape.delete()
        for etape in instances:
            etape._autorise_plateforme = True
            etape.save()
        formset.save_m2m()
    actions = ("publier",)

    def has_add_permission(self, request):
        # Les versions se créent depuis la liste des parcours
        # (action « Créer un brouillon »).
        return False

    def has_delete_permission(self, request, obj=None):
        if obj is not None and not obj.modifiable:
            return False
        return super().has_delete_permission(request, obj)

    @admin.action(description="Publier les brouillons sélectionnés", permissions=["change"])
    def publier(self, request, queryset):
        for version in queryset:
            try:
                version.publier(request.user)
            except ValidationError as erreur:
                messages.error(
                    request,
                    f"{version} : " + " ".join(erreur.messages),
                )
            else:
                messages.success(request, f"{version.parcours} : v{version.numero} publiée.")


@admin.register(QuotaParcours)
class QuotaParcoursAdmin(CentreAdminMixin, admin.ModelAdmin):
    chemin_centre = "parcours__centre"

    aide_liste = ("Nombre de places par jour et par période (matin, après-midi), pour les parcours soumis à quota "
                  "(dentiste). Chaque changement est enregistré dans « Modifications de quotas ».")
    list_display = ("parcours", "jour_semaine", "periode", "nombre_places", "validite")

    @admin.display(description="Valable", ordering="date_debut")
    def validite(self, obj):
        debut = obj.date_debut.strftime("%d/%m/%Y")
        return f"du {debut} au {obj.date_fin.strftime('%d/%m/%Y')}" if obj.date_fin else f"depuis le {debut}"

    list_filter = ("parcours", "jour_semaine", "periode")
    list_select_related = ("parcours", "parcours__centre")

    def save_model(self, request, obj, form, change):
        enregistrer_quota(obj, request.user)

    def delete_model(self, request, obj):
        supprimer_quota(obj, request.user)

    def delete_queryset(self, request, queryset):
        for quota in queryset:
            supprimer_quota(quota, request.user)


@admin.register(ModificationQuota)
class ModificationQuotaAdmin(CentreAdminMixin, admin.ModelAdmin):
    chemin_centre = "parcours__centre"

    aide_liste = "Historique des changements de quotas : qui, quand, valeurs avant et après."
    list_display = ("date", "parcours", "action", "auteur")
    list_filter = ("action", "parcours")
    list_select_related = ("parcours", "parcours__centre", "auteur")
    readonly_fields = (
        "quota",
        "parcours",
        "action",
        "auteur",
        "valeurs_avant",
        "valeurs_apres",
        "date",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
