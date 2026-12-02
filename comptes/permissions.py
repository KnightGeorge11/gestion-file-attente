"""
Vérification des droits métier.

Les droits sont portés par les affectations : une affectation relie un
utilisateur, un centre et un rôle (groupe Django). Elle couvre tous les
services du centre ou une liste de services. Des permissions individuelles
peuvent s'y ajouter. Le contrôle se fait toujours avec un centre (et un
service lorsque l'action concerne un service).
"""

from django.contrib.auth.models import Permission

from centres.access import est_administrateur_central
from core.memo import memorise

from .models import AffectationService, AffectationUtilisateur, sans_service_autorise
from .presence import ROLE_ACCUEIL, relais_accueil


def _codes(permissions):
    return {
        f"{app}.{code}"
        for app, code in permissions.values_list(
            "content_type__app_label", "codename"
        )
    }


def permissions_affectation(affectation):
    """Ensemble des permissions « app.codename » d'une affectation."""
    cache = getattr(affectation, "_cache_permissions", None)

    if cache is not None:
        return cache

    perms = set()

    if affectation.groupe_id:
        perms |= _codes(
            Permission.objects.filter(group__id=affectation.groupe_id)
        )

    perms |= _codes(affectation.permissions.all())
    affectation._cache_permissions = perms
    return perms


def affectation_active(utilisateur, centre):
    if centre is None or not getattr(utilisateur, "is_authenticated", False):
        return None

    return memorise(("affectation", utilisateur.pk, centre.pk), lambda: (
        AffectationUtilisateur.objects
        .filter(utilisateur=utilisateur, centre=centre, actif=True, centre__actif=True)
        .select_related("groupe")
        .first()
    ))


def service_dans_portee(affectation, service):
    services = memorise(("portee", affectation.pk), lambda: set(
        AffectationService.objects.filter(affectation=affectation).values_list("service_id", flat=True)
    ))
    if not services:
        # Soignant sans service coché : aucun service (audit du 02/12/2026).
        return not sans_service_autorise(affectation)
    return service.pk in services


def a_droit(utilisateur, permission, centre, service=None):
    """
    Vérifie qu'un utilisateur possède `permission` (« app.codename »)
    dans `centre`, et pour `service` si fourni.
    """
    if not getattr(utilisateur, "is_authenticated", False):
        return False

    if not utilisateur.is_active or centre is None or not centre.actif:
        return False

    if service is not None:
        if service.centre_id != centre.pk or not service.actif:
            return False

    if est_administrateur_central(utilisateur):
        return True

    affectation = affectation_active(utilisateur, centre)

    if affectation is None:
        return False

    relais = None
    if service is not None and not service_dans_portee(affectation, service):
        # Infirmerie en relais de l'accueil (24/11/2026) : la file de l'accueil
        # lui est ouverte tant qu'aucun agent d'accueil n'est connecté.
        relais = service.est_accueil and relais_accueil(affectation, centre)
        if not relais:
            return False

    if permission in permissions_affectation(affectation):
        return True
    if service is not None and not service.est_accueil:
        return False
    # Droits de l'accueil (orienter les demandes, annuler un ticket…) pendant le relais.
    from .presence import est_relais_possible

    if not est_relais_possible(affectation):
        return False
    if permission not in permissions_role(ROLE_ACCUEIL):
        return False
    if relais is None:
        relais = relais_accueil(affectation, centre)
    return relais


def permissions_role(nom):
    """Permissions « app.codename » d'un rôle (groupe Django)."""
    return memorise(("role", nom), lambda: _codes(Permission.objects.filter(group__name=nom)))


# Décision du 19/11/2026 : tout passe d'abord par l'accueil. Les
# administrateurs de centre, les responsables et la direction n'appellent
# aucun ticket (circuit.services.appeler) ; l'accueil leur transmet les
# demandes « Autre ». L'administrateur de la plateforme, lui, peut tout faire
# (décision du 01/12/2026) : il appelle comme un agent, dans tous les services.
ROLES_APPEL_AUTRES_SEULEMENT = {"Responsable", "Direction", "Administrateur de centre", "Médecin en chef"}


def appel_limite_aux_autres(utilisateur, centre):
    """Vrai si l'utilisateur ne doit appeler aucun ticket dans ce centre (tout passe par l'accueil)."""
    if est_administrateur_central(utilisateur):
        return False
    affectation = affectation_active(utilisateur, centre)
    return bool(
        affectation is not None
        and affectation.groupe_id
        and affectation.groupe.name in ROLES_APPEL_AUTRES_SEULEMENT
    )


def voit_autres_seulement(utilisateur, centre):
    """
    La direction et l'administrateur de centre n'appellent et ne voient que
    les tickets « Autre » : jamais les patients (décisions du 19/11/2026).
    """
    if est_administrateur_central(utilisateur):
        return False
    affectation = affectation_active(utilisateur, centre)
    return bool(
        affectation is not None
        and affectation.groupe_id
        and affectation.groupe.name in ("Direction", "Administrateur de centre", "Médecin en chef")
    )


def permissions_tous_centres(utilisateur):
    """Union des permissions de toutes les affectations actives (menus)."""
    perms = set()

    for affectation in AffectationUtilisateur.objects.filter(
        utilisateur=utilisateur, actif=True, centre__actif=True
    ):
        perms |= permissions_affectation(affectation)

    return perms
