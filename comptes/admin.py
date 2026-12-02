
from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group, Permission
from django.db.models import Q

from centres.access import est_administrateur_central
from django.utils import timezone
from django.utils.html import format_html

from core.admin import CentreAdminMixin, ListeLisibleMixin, centres_administres, etat_actif, oui_non, pastille

from .models import (
    ROLES_SERVICE_OBLIGATOIRE,
    Utilisateur,
    AffectationUtilisateur,
    AffectationService,
    sans_service_autorise,
)


def permissions_metier():
    """
    Permissions qu'un administrateur de centre peut ajouter à une
    affectation : uniquement les permissions métier des rôles (appeler,
    orienter, quota…), jamais celles de l'administration Django (centres,
    rôles, journal d'audit…). Audit du 20/11/2026 : sans cette liste, il
    pouvait s'attribuer des droits sur toute la plateforme.
    """
    from .management.commands.initialiser_roles import ROLES

    codes = {code for liste in ROLES.values() for code in liste}
    filtre = Q(pk__in=[])
    for code in codes:
        app, codename = code.split(".")
        filtre |= Q(content_type__app_label=app, codename=codename)
    return Permission.objects.filter(filtre)


ROLE_ADMIN_CENTRE = "Administrateur de centre"


def roles_metier():
    """
    Rôles (groupes) qu'un administrateur de centre peut attribuer : tous les
    rôles métier, sauf « Administrateur de centre » (réservé à
    l'administrateur de la plateforme).
    """
    return roles_proposes().exclude(name=ROLE_ADMIN_CENTRE)


def roles_proposes():
    """
    Rôles proposés dans l'administration, pour la plateforme aussi : sans les
    anciens rôles remplacés par « Soignant » (audit du 02/12/2026).
    """
    from .gestion import ROLES_ANCIENS
    from .management.commands.initialiser_roles import ROLES

    return Group.objects.filter(name__in=ROLES).exclude(name__in=ROLES_ANCIENS)


class _ServiceObligatoireFormSet(forms.BaseInlineFormSet):
    """Soignant : au moins un service coché (audit du 02/12/2026), comme dans la page Comptes."""

    def clean(self):
        super().clean()
        affectation = self.instance
        if not sans_service_autorise(affectation):
            return
        services = [f for f in self.forms if f.cleaned_data and not f.cleaned_data.get("DELETE")
                    and f.cleaned_data.get("service")]
        if not services:
            raise forms.ValidationError(
                f"Rôle « {affectation.groupe.name} » : cochez au moins le service où il travaille "
                "(sinon il n'a accès à aucun service).")


class _RoleAvecServiceFormSet(forms.BaseInlineFormSet):
    """
    Fiche du compte : pas de champ « services » ici. Un soignant s'y crée donc
    sans service ; on le refuse avec la marche à suivre (audit du 02/12/2026).
    """

    def clean(self):
        super().clean()
        for f in self.forms:
            donnees = getattr(f, "cleaned_data", None) or {}
            groupe = donnees.get("groupe")
            if donnees.get("DELETE") or groupe is None or groupe.name not in ROLES_SERVICE_OBLIGATOIRE:
                continue
            if f.instance.pk is None or not f.instance.services_autorises.exists():
                f.add_error("groupe", (
                    f"Rôle « {groupe.name} » : son service est obligatoire. Créez ce compte depuis l'onglet "
                    "Comptes, ou réglez ses services dans « Centres et services des comptes »."))


def comptes_geres(utilisateur):
    """
    Comptes qu'un administrateur de centre peut voir, modifier et dont il
    peut changer le mot de passe : ni les comptes de la plateforme, ni ceux
    qui ont une affectation dans un centre qu'il n'administre pas (sinon il
    pourrait prendre la main sur un compte d'un autre centre).
    """
    comptes = Utilisateur.objects.all()
    if est_administrateur_central(utilisateur):
        return comptes
    centres = centres_administres(utilisateur, Utilisateur)
    hors_perimetre = AffectationUtilisateur.objects.exclude(centre__in=centres).values("utilisateur")
    # Les autres administrateurs de centre relèvent de la plateforme seule
    # (relecture du 23/11/2026) : pas de changement de mot de passe, de
    # désactivation ni de rétrogradation entre administrateurs d'un centre.
    autres_administrateurs = (
        comptes.filter(
            Q(type_compte=Utilisateur.TypeCompte.ADMIN_CENTRE)
            | Q(affectations__groupe__name=ROLE_ADMIN_CENTRE)
        )
        .exclude(pk=utilisateur.pk)
        .values("pk")
    )
    return (
        comptes.exclude(is_superuser=True)
        .exclude(type_compte=Utilisateur.TypeCompte.ADMINISTRATEUR)
        .exclude(pk__in=hors_perimetre)
        .exclude(pk__in=autres_administrateurs)
    )


class AffectationServiceInline(admin.TabularInline):
    model = AffectationService
    formset = _ServiceObligatoireFormSet
    extra = 0

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        champ = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "service" and not est_administrateur_central(request.user):
            champ.queryset = champ.queryset.filter(
                centre__in=centres_administres(request.user, AffectationUtilisateur)
            )
        return champ


class AffectationUtilisateurInline(admin.TabularInline):
    model = AffectationUtilisateur
    formset = _RoleAvecServiceFormSet
    extra = 0
    # Plus l'ancien champ « Role » (Agent / Responsable) : le rôle est le groupe (27/11/2026).
    fields = ("centre", "groupe", "actif")
    verbose_name = "Rôle dans un centre"
    verbose_name_plural = "Rôles dans les centres"

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if est_administrateur_central(request.user):
            return queryset
        # Une affectation « Administrateur de centre » n'est jamais dans le
        # formulaire : son rôle n'est pas dans la liste proposée, le navigateur
        # enverrait un rôle vide et l'administrateur perdrait ses droits sans
        # le voir (relecture du 23/11/2026).
        return queryset.filter(
            centre__in=centres_administres(request.user, AffectationUtilisateur)
        ).exclude(groupe__name=ROLE_ADMIN_CENTRE)

    def _sa_propre_fiche(self, request, obj):
        return (obj is not None and obj.pk == request.user.pk
                and not est_administrateur_central(request.user))

    # Sur sa propre fiche, l'administrateur de centre ne touche pas à ses
    # affectations (même règle que la page Affectation).
    def has_add_permission(self, request, obj=None):
        return not self._sa_propre_fiche(request, obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not self._sa_propre_fiche(request, obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not self._sa_propre_fiche(request, obj) and super().has_delete_permission(request, obj)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "groupe":
            kwargs["queryset"] = roles_proposes()   # plus les anciens rôles (02/12/2026)
        if not est_administrateur_central(request.user):
            if db_field.name == "centre":
                kwargs["queryset"] = centres_administres(request.user, AffectationUtilisateur)
            elif db_field.name == "groupe":
                kwargs["queryset"] = roles_metier()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class _CasePlateforme:
    """
    Type de compte remplacé par une case (01/12/2026) : « Administrateur de la
    plateforme ». Administrateur de centre ou agent se déduit du rôle.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "admin_plateforme" in self.fields and self.instance is not None and self.instance.pk:
            # Superutilisateur compris (audit du 02/12/2026) : la case dit la vérité.
            self.fields["admin_plateforme"].initial = est_administrateur_central(self.instance)


def _formulaire_avec_case(base):
    from django import forms

    return type(f"{base.__name__}Plateforme", (_CasePlateforme, base), {
        "admin_plateforme": forms.BooleanField(
            label="Administrateur de la plateforme", required=False,
            help_text="Tous les centres et l'administration. Sinon : administrateur de centre ou agent, "
                      "selon le rôle choisi en bas de la fiche."),
    })


class SoignantSansServiceFilter(admin.SimpleListFilter):
    """
    Soignants actifs sans aucun service coché dans un centre (02/12/2026) :
    depuis l'audit, ils n'ont accès à aucun service ; à corriger un par un.
    """

    title = "soignant sans service"
    parameter_name = "soignant_sans_service"

    def lookups(self, request, model_admin):
        return (("1", "Soignant sans service"),)

    def queryset(self, request, queryset):
        if self.value() != "1":
            return queryset
        return queryset.filter(
            is_active=True,
            affectations__actif=True,
            affectations__groupe__name__in=ROLES_SERVICE_OBLIGATOIRE,
            affectations__services_autorises__isnull=True,
        ).distinct()


@admin.register(Utilisateur)
class UtilisateurAdmin(ListeLisibleMixin, UserAdmin):
    aide_liste = ("Comptes du personnel : chacun se connecte avec son compte. Le rôle et les services se règlent dans "
                  "l'affectation du compte à un centre (en bas de la fiche). Un compte quitté est désactivé, jamais supprimé.")
    list_display = ("nom_complet", "username", "type_compte", "roles", "connexion", "etat")
    list_display_links = ("nom_complet", "username")

    @admin.display(description="Nom", ordering="last_name")
    def nom_complet(self, obj):
        return obj.get_full_name() or "—"

    @admin.display(description="Rôle (centre)")
    def roles(self, obj):
        roles = [
            f"{a.groupe.name if a.groupe_id else a.get_role_display()} ({a.centre.code})"
            for a in obj.affectations.all() if a.actif
        ]
        return ", ".join(roles) or "—"

    @admin.display(description="Connexion")
    def connexion(self, obj):
        from .presence import utilisateurs_connectes

        if obj.pk in utilisateurs_connectes():
            texte = pastille("Connecté", "ok")
        elif obj.last_login:
            texte = format_html('<span class="discret-admin">{}</span>', timezone.localtime(obj.last_login).strftime("%d/%m/%Y"))
        else:
            texte = format_html('<span class="discret-admin">{}</span>', "jamais")
        return texte

    @admin.display(description="État", ordering="is_active")
    def etat(self, obj):
        return etat_actif(obj.is_active, "Actif", "Désactivé")

    list_filter = (
        SoignantSansServiceFilter,
        "type_compte",
        "is_active",
        "is_staff",
        "is_superuser",
    )

    # Fiche simplifiée (27/11/2026) : l'essentiel d'abord, le technique replié.
    # Le rôle dans chaque centre se règle en bas (« Rôles dans les centres »).
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Identité", {"fields": ("first_name", "last_name", "telephone", "email")}),
        ("Accès", {"fields": ("admin_plateforme", "is_active"),
                   "description": "Un compte quitté est désactivé (case « Actif » décochée), jamais supprimé."}),
        ("Avancé (plateforme)", {"fields": ("is_staff", "is_superuser", "groups", "user_permissions",
                                            "last_login", "date_joined"), "classes": ("collapse",)}),
    )

    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "password1", "password2")}),
        ("Identité", {"fields": ("first_name", "last_name", "telephone", "admin_plateforme")}),
    )

    inlines = (AffectationUtilisateurInline,)
    actions = ("desactiver",)

    # Champs donnant des droits transversaux : modifiables uniquement par
    # l'administrateur central (pas d'élévation de privilèges).
    CHAMPS_SENSIBLES = ("is_superuser", "is_staff", "admin_plateforme", "groups", "user_permissions")

    form = _formulaire_avec_case(UserAdmin.form)

    @admin.display(description="Administrateur de la plateforme")
    def admin_plateforme(self, obj):
        # Affichage en lecture seule (administrateur de centre).
        return oui_non(obj is not None and est_administrateur_central(obj))
    add_form = _formulaire_avec_case(UserAdmin.add_form)

    def save_related(self, request, form, formsets, change):
        # Rôles enregistrés d'abord : le type du compte en dépend.
        super().save_related(request, form, formsets, change)
        if "admin_plateforme" not in form.cleaned_data or not est_administrateur_central(request.user):
            return
        compte = form.instance
        if form.cleaned_data["admin_plateforme"]:
            voulu = Utilisateur.TypeCompte.ADMINISTRATEUR
        elif compte.affectations.filter(actif=True, groupe__name="Administrateur de centre").exists():
            voulu = Utilisateur.TypeCompte.ADMIN_CENTRE
        else:
            voulu = Utilisateur.TypeCompte.AGENT
        if compte.pk == request.user.pk and voulu != Utilisateur.TypeCompte.ADMINISTRATEUR:
            # Jamais se retirer soi-même la plateforme par erreur ; on le dit (audit du 02/12/2026).
            from django.contrib import messages

            messages.warning(request, "Vous ne pouvez pas vous retirer vous-même « Administrateur de la "
                                      "plateforme » : demandez-le à un autre administrateur de la plateforme.")
            return
        changes = []
        if compte.type_compte != voulu:
            compte.type_compte = voulu
            changes.append("type_compte")
        if voulu != Utilisateur.TypeCompte.ADMINISTRATEUR and compte.is_superuser:
            # Case décochée : plus de superutilisateur caché derrière « Agent » (audit du 02/12/2026).
            compte.is_superuser = False
            changes.append("is_superuser")
        if changes:
            compte.save()

    def get_queryset(self, request):
        # Rôles affichés dans la liste sans une requête par compte.
        queryset = super().get_queryset(request).prefetch_related("affectations__groupe", "affectations__centre")
        if est_administrateur_central(request.user):
            return queryset
        # Administrateur d'un centre : comptes des centres qu'il administre,
        # jamais ceux de la plateforme ni ceux rattachés à un autre centre
        # (pas de changement de mot de passe hors de son périmètre).
        return queryset.filter(
            affectations__centre__in=centres_administres(request.user, Utilisateur),
            pk__in=comptes_geres(request.user),
        ).distinct()

    def get_readonly_fields(self, request, obj=None):
        champs = super().get_readonly_fields(request, obj)
        if est_administrateur_central(request.user):
            return champs
        return tuple(champs) + self.CHAMPS_SENSIBLES

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None and not est_administrateur_central(request.user):
            # Création : les champs sensibles sont absents du formulaire.
            return [
                (titre, {**options, "fields": tuple(
                    f for f in options["fields"] if f not in self.CHAMPS_SENSIBLES
                )})
                for titre, options in fieldsets
            ]
        return fieldsets

    def has_delete_permission(self, request, obj=None):
        # Les comptes sont désactivés ; seul l'administrateur de la plateforme
        # peut en supprimer un (01/12/2026), jamais le sien.
        if obj is not None and obj.pk == request.user.pk:
            return False
        return est_administrateur_central(request.user)

    def get_deleted_objects(self, objs, request):
        # Un compte qui a déjà servi (journal d'audit, événements) ne se supprime
        # pas : on l'affiche comme « protégé » au lieu d'une erreur de la base.
        supprimes, compte, permissions, proteges = super().get_deleted_objects(objs, request)
        from audit.models import JournalAudit
        from circuit.models import Evenement

        for compte_a_supprimer in objs:
            if (JournalAudit.objects.filter(utilisateur=compte_a_supprimer).exists()
                    or Evenement.objects.filter(agent=compte_a_supprimer).exists()):
                proteges = [*proteges, f"Compte {compte_a_supprimer} : déjà utilisé (journal d'audit) — "
                                       "désactivez-le plutôt"]
        return supprimes, compte, permissions, proteges

    def delete_model(self, request, obj):
        # Le modèle refuse toute suppression (Utilisateur.delete) ; ici, après
        # les vérifications ci-dessus (rien de protégé) et pour l'administrateur
        # de la plateforme seulement, on supprime vraiment (01/12/2026).
        from django.db import models

        if not self.has_delete_permission(request, obj):
            raise PermissionError
        models.Model.delete(obj)

    @admin.action(description="Désactiver les comptes sélectionnés", permissions=["change"])
    def desactiver(self, request, queryset):
        for utilisateur in queryset:
            utilisateur.is_active = False
            utilisateur.save(update_fields=["is_active"])


@admin.register(AffectationUtilisateur)
class AffectationUtilisateurAdmin(CentreAdminMixin, admin.ModelAdmin):
    inlines = (AffectationServiceInline,)
    # Formulaire simplifié (27/11/2026) : le compte, le centre, le rôle et la
    # salle ; les droits en plus du rôle sont repliés (rarement utiles).
    fieldsets = (
        (None, {"fields": ("utilisateur", "centre", "groupe", "actif")}),
        ("Salle (médecins seulement)", {"fields": ("salle",),
                                        "description": "Ignorée pour les autres rôles. Annoncée à l'écran (« Salle 1 »)."}),
        ("Avancé : droits en plus du rôle", {"fields": ("permissions",), "classes": ("collapse",),
                                             "description": "Rarement utile : le rôle donne déjà les droits."}),
    )

    aide_liste = ("Une affectation donne à un compte un rôle dans un centre (Accueil, Infirmerie, Médecin…), "
                  "pour tous les services ou seulement certains. La salle (médecins seulement) est annoncée à l'écran.")
    list_display = ("utilisateur", "centre", "role_du_compte", "services", "etat")

    @admin.display(description="Rôle", ordering="groupe__name")
    def role_du_compte(self, obj):
        return obj.groupe.name if obj.groupe_id else obj.get_role_display()

    @admin.display(description="Services")
    def services(self, obj):
        noms = [s.service.nom for s in obj.services_autorises.all()]
        return ", ".join(noms) if noms else pastille("Tous", "neutre")

    @admin.display(description="État", ordering="actif")
    def etat(self, obj):
        return etat_actif(obj.actif, "Active", "Inactive")

    list_filter = (
        "centre",
        "groupe",
        "actif",
    )

    def has_delete_permission(self, request, obj=None):
        # Désactiver l'affectation plutôt que la supprimer (historique) ; seul
        # l'administrateur de la plateforme peut la supprimer (01/12/2026).
        return est_administrateur_central(request.user)

    def has_change_permission(self, request, obj=None):
        # Personne ne modifie sa propre affectation, sauf l'administrateur
        # de la plateforme (pas d'auto-attribution de droits).
        if obj is not None and obj.utilisateur_id == request.user.pk and not est_administrateur_central(request.user):
            return False
        # Ni celle d'un autre administrateur ou d'un compte de la plateforme
        # (relecture du 23/11/2026) : consultation seulement.
        if (
            obj is not None
            and not est_administrateur_central(request.user)
            and not comptes_geres(request.user).filter(pk=obj.utilisateur_id).exists()
        ):
            return False
        return super().has_change_permission(request, obj)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "groupe":
            kwargs["queryset"] = roles_proposes()   # plus les anciens rôles (02/12/2026)
        champ = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if not est_administrateur_central(request.user):
            if db_field.name == "utilisateur":
                # Seulement les comptes déjà affectés à ses centres : un compte
                # sans affectation (créé par la plateforme pour un autre
                # centre) n'est pas récupérable (relecture du 23/11/2026).
                champ.queryset = comptes_geres(request.user).filter(
                    affectations__centre__in=centres_administres(request.user, AffectationUtilisateur)
                ).exclude(pk=request.user.pk).distinct()
            elif db_field.name == "groupe":
                champ.queryset = roles_metier()
        return self.formfield_for_foreignkey_libelles(champ, db_field)

    def formfield_for_foreignkey_libelles(self, champ, db_field):
        if db_field.name == "groupe":
            champ.label = "Rôle"
        return champ

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        champ = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == "permissions":
            # Droits métier seulement, en français (plus la liste technique de Django).
            champ.queryset = permissions_metier().order_by("name")
            champ.label_from_instance = lambda permission: permission.name
            champ.label = "Droits en plus"
        return champ

    search_fields = (
        "utilisateur__username",
        "utilisateur__first_name",
        "utilisateur__last_name",
        "centre__nom",
    )

    list_select_related = (
        "utilisateur",
        "centre",
        "groupe",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("services_autorises__service")


# Les rôles (groupes) sont communs à tous les centres : seul l'administrateur
# de la plateforme les voit et les modifie.
admin.site.unregister(Group)


@admin.register(Group)
class RoleAdmin(ListeLisibleMixin, GroupAdmin):
    aide_liste = "Rôles (groupes de droits) : ce que chaque rôle peut faire. Réservé à l'administrateur de la plateforme."

    def _central(self, request):
        return est_administrateur_central(request.user)

    def has_module_permission(self, request):
        return self._central(request)

    def has_view_permission(self, request, obj=None):
        return self._central(request)

    def has_add_permission(self, request):
        return self._central(request)

    def has_change_permission(self, request, obj=None):
        return self._central(request)

    def has_delete_permission(self, request, obj=None):
        return self._central(request)
