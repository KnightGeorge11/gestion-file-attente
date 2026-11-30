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


def installer(site):
    for model_admin in site._registry.values():
        ajouter_boutons(model_admin)
