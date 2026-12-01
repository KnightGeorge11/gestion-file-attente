"""
Boutons « Modifier », « Supprimer » (ou « Voir ») sur chaque ligne des listes
de l'administration (30/11/2026 : « facilite la modif et suppression dans
toutes les pages »). Les droits de chaque page sont respectés : l'historique
(tickets, journal d'audit, versions publiées…) n'affiche que « Voir », et
« Supprimer » mène à la page de confirmation habituelle de Django.
"""

import types

from django.contrib.admin.utils import quote
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html, format_html_join


def _adresse(model_admin, vue, obj):
    meta = model_admin.model._meta
    try:
        return reverse(f"admin:{meta.app_label}_{meta.model_name}_{vue}", args=[quote(obj.pk)],
                       current_app=model_admin.admin_site.name)
    except NoReverseMatch:
        return None


def ajouter_boutons(model_admin):
    """Ajoute la colonne « Actions » à la liste de ce module (appelé une fois au démarrage)."""
    origine = model_admin.get_list_display

    def get_list_display(self, request):
        colonnes = list(origine(request))

        def actions(obj):
            boutons = []
            if model_admin.has_change_permission(request, obj):
                boutons.append(("action-ligne", _adresse(model_admin, "change", obj), "Modifier"))
            elif model_admin.has_view_permission(request, obj):
                boutons.append(("action-ligne", _adresse(model_admin, "change", obj), "Voir"))
            if model_admin.has_delete_permission(request, obj):
                boutons.append(("action-ligne supprimer", _adresse(model_admin, "delete", obj), "Supprimer"))
            return format_html_join(" ", '<a class="{}" href="{}">{}</a>',
                                    ((c, u, t) for c, u, t in boutons if u))

        actions.short_description = "Actions"
        return (*colonnes, actions)

    model_admin.get_list_display = types.MethodType(get_list_display, model_admin)
    return model_admin


# Pouvoirs de l'administrateur de la plateforme (décision du 01/12/2026) : il
# modifie et supprime tout, sauf le journal d'audit. Supprimer passe par la
# suppression en cascade (core.suppression) : l'objet et tout ce qui en dépend.
JAMAIS = {"audit.JournalAudit"}
# Tickets et leur suivi : modifiables par lui (le suivi des événements, lui,
# reste en ajout seulement : il peut seulement être supprimé avec son ticket).
MODIFIABLES = {"circuit.Ticket", "circuit.Appel", "circuit.Transfert", "circuit.ReservationQuota",
               "circuit.DemandeAutre", "circuit.Notification"}


def ouvrir_a_la_plateforme(model_admin):
    from django.conf import settings

    from centres.access import est_administrateur_central

    from .suppression import plan, resume, supprimer_en_cascade

    label = model_admin.model._meta.label
    if label in JAMAIS:
        return model_admin
    plateforme = lambda request: est_administrateur_central(request.user)  # noqa: E731
    origine = {nom: getattr(model_admin, nom) for nom in (
        "has_delete_permission", "has_change_permission", "get_deleted_objects", "delete_model", "delete_queryset")}

    def has_delete_permission(self, request, obj=None):
        if plateforme(request):
            # Jamais son propre compte.
            return not (obj is not None and label == settings.AUTH_USER_MODEL and obj.pk == request.user.pk)
        return origine["has_delete_permission"](request, obj)

    def has_change_permission(self, request, obj=None):
        return plateforme(request) or origine["has_change_permission"](request, obj)

    def get_deleted_objects(self, objs, request):
        if not plateforme(request):
            return origine["get_deleted_objects"](objs, request)
        objs = list(objs)
        ordre, _, blocages = plan(objs)
        bilan = resume(ordre)
        lignes = [f"{n} × {nom}" for nom, n in bilan.items()]
        return ([str(o) for o in objs] + [["Suppression en cascade, définitive :", lignes]],
                bilan, set(), blocages)

    def delete_model(self, request, obj):
        if not plateforme(request):
            return origine["delete_model"](request, obj)
        supprimer_en_cascade([obj], request.user, request)

    def delete_queryset(self, request, queryset):
        if not plateforme(request):
            return origine["delete_queryset"](request, queryset)
        supprimer_en_cascade(list(queryset), request.user, request)

    model_admin.has_delete_permission = types.MethodType(has_delete_permission, model_admin)
    if label in MODIFIABLES:
        model_admin.has_change_permission = types.MethodType(has_change_permission, model_admin)
    model_admin.get_deleted_objects = types.MethodType(get_deleted_objects, model_admin)
    model_admin.delete_model = types.MethodType(delete_model, model_admin)
    model_admin.delete_queryset = types.MethodType(delete_queryset, model_admin)
    return model_admin


def installer(site):
    for model_admin in site._registry.values():
        ouvrir_a_la_plateforme(model_admin)
        ajouter_boutons(model_admin)
