"""
Ajout d'un service à la borne en une seule étape (décision du 27/11/2026).

Avant, il fallait dans l'administration : créer le service (et sa file),
créer un parcours, créer un brouillon, y ajouter les étapes (accueil, puis
le service), puis publier. Ici, on donne un nom et on indique si le patient
passe d'abord par l'infirmerie : tout le reste est fait d'un coup.

Un « parcours », c'est le chemin du patient pour un choix de la borne :
« Médecin » = Accueil → Infirmerie → Médecin. La lettre des tickets
(M 001) est celle du parcours.
"""

import re
import string
import unicodedata

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from centres.models import Service

from .models import EtapeParcours, Parcours


def _ascii_majuscules(texte):
    texte = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", "", texte.upper())


def lettres_libres(centre):
    from circuit.services import PREFIXE_AUTRE

    prises = set(Parcours.objects.filter(centre=centre).values_list("prefixe", flat=True))
    return [l for l in string.ascii_uppercase if l not in prises and l != PREFIXE_AUTRE]


def lettre_proposee(centre, nom):
    """Première lettre libre du nom (« Kiné » → K), sinon la première lettre libre."""
    libres = lettres_libres(centre)
    for lettre in _ascii_majuscules(nom):
        if lettre in libres:
            return lettre
    return libres[0] if libres else None


def meme_nom(a, b):
    """« Médecin » = « medecin » = « MEDECIN » : accents et majuscules ignorés (30/11/2026)."""
    return bool(_ascii_majuscules(a)) and _ascii_majuscules(a) == _ascii_majuscules(b)


def service_du_nom(centre, nom):
    """Service du centre portant ce nom, accents et majuscules ignorés."""
    return next((s for s in Service.objects.filter(centre=centre).order_by("-actif", "pk") if meme_nom(s.nom, nom)),
                None)


def parcours_du_nom(centre, nom):
    """Bouton de la borne portant ce nom, accents et majuscules ignorés."""
    return next((p for p in Parcours.objects.filter(centre=centre).order_by("-actif", "pk")
                 if meme_nom(p.libelle_borne, nom)), None)


def file_pour_le_chemin(service):
    """
    File d'attente du service pour une étape du chemin (30/11/2026). Un
    service dont la file principale a été supprimée ou décochée faisait
    échouer « Mettre à la borne » (erreur serveur) : on reprend sa première
    file en service comme file principale, ou on la recrée.
    """
    from centres.models import FileAttente

    file = service.file_par_defaut()
    if file is not None:
        return file
    file = service.files.filter(actif=True).order_by("pk").first()
    if file is not None:
        FileAttente.objects.filter(pk=file.pk).update(par_defaut=True)
        file.par_defaut = True
        return file
    return FileAttente.objects.create(centre_id=service.centre_id, service=service,
                                      code=_code_libre_file(service), nom=service.nom, par_defaut=True)


def _code_libre_file(service):
    base = (_ascii_majuscules(service.code) or "F")[:20]
    code, rang = base, 1
    while service.files.filter(code=code).exists():
        rang += 1
        code = f"{base[:20 - len(str(rang))]}{rang}"
    return code


def _code_libre(modele, centre, base, longueur):
    base = (_ascii_majuscules(base) or "SRV")[:longueur]
    code, rang = base, 1
    while modele.objects.filter(centre=centre, code=code).exists():
        rang += 1
        code = f"{base[:longueur - len(str(rang))]}{rang}"
    return code


def service_infirmerie(centre):
    return (
        Service.objects.filter(centre=centre, actif=True, code__iexact="INF").first()
        or Service.objects.filter(centre=centre, actif=True, nom__iexact="Infirmerie").first()
    )


def circuit(parcours):
    """« Accueil → Infirmerie → Médecin » (version en vigueur), ou None."""
    version = parcours.version_publiee()
    if version is None:
        return None
    return " → ".join(e.service.nom for e in version.etapes.select_related("service").order_by("ordre"))


def proposer_sur_toutes_les_bornes(parcours):
    """
    Ajoute le service aux bornes du centre qui n'affichent qu'une sélection
    de services (30/11/2026) : sinon un service ajouté après cette sélection
    n'apparaissait sur aucune de ces bornes. Les bornes réglées sur « tous les
    services » le proposent déjà.
    """
    from centres.models import Borne

    for borne in Borne.objects.filter(centre_id=parcours.centre_id, parcours__isnull=False).distinct():
        borne.parcours.add(parcours)


def etapes_du_chemin(parcours):
    """Services du chemin publié après l'accueil (identifiants, dans l'ordre)."""
    version = parcours.version_publiee()
    if version is None:
        return []
    return [e.service_id for e in version.etapes.select_related("service").order_by("ordre")
            if not e.service.est_accueil]


def lignes_editeur_chemin(parcours, cases_vides=2):
    """Cases de l'éditeur : les étapes actuelles, puis quelques cases vides pour en ajouter."""
    etapes = etapes_du_chemin(parcours)
    return etapes + [None] * max(cases_vides, 1 if not etapes else 0)


@transaction.atomic
def publier_nouveau_chemin(parcours, services_ids, utilisateur=None):
    """
    Chemin du patient personnalisé (01/12/2026) : Accueil, puis les services
    choisis, dans l'ordre. Nouvelle version publiée ; les tickets déjà émis
    gardent la leur (règles Trello : l'accueil d'abord, jamais la pharmacie).
    """
    centre = parcours.centre
    accueil = Service.objects.filter(centre=centre, est_accueil=True, actif=True).first()
    if accueil is None:
        raise ValidationError("Ce centre n'a pas de service d'accueil actif.")
    ids = [i for i in services_ids if i]
    if not ids:
        raise ValidationError("Choisissez au moins un service après l'accueil.")
    if len(set(ids)) != len(ids):
        raise ValidationError("Un même service ne peut pas apparaître deux fois dans le chemin.")
    services = {s.pk: s for s in Service.objects.filter(centre=centre, actif=True, pk__in=ids)}
    if len(services) != len(ids):
        raise ValidationError("Choisissez des services en service de ce centre.")
    for service in services.values():
        if service.est_pharmacie:
            raise ValidationError("La pharmacie n'est jamais une étape : chaque service y envoie le patient "
                                  "s'il le faut.")
        if service.est_accueil:
            raise ValidationError("L'accueil est toujours la première étape : inutile de l'ajouter.")
    if ids == etapes_du_chemin(parcours):
        raise ValidationError("C'est déjà le chemin actuel : rien n'a changé.")
    etapes = [accueil] + [services[i] for i in ids]
    version = parcours.creer_brouillon()
    version.etapes.all().delete()   # brouillon éventuel commencé ailleurs
    for ordre, etape in enumerate(etapes, start=1):
        EtapeParcours.objects.create(version=version, ordre=ordre, service=etape, file=file_pour_le_chemin(etape))
    version.publier(utilisateur)
    return version


def bornes_sans(parcours, bornes):
    """Bornes en service qui n'affichent pas ce service (réglées sur une sélection sans lui)."""
    if not parcours.actif or not parcours.visible_borne:
        return []
    return [b for b in bornes if b.actif and b.choisis and parcours.pk not in b.choisis]


def parcours_vers_service_desactive():
    """
    Parcours dont le chemin publié passe par un service désactivé (03/12/2026) :
    on les cache de la borne et de la page Borne, car le patient serait bloqué
    à ce service. Ils reviennent seuls si le service est réactivé.
    """
    from parcours.models import ParcoursVersion

    return ParcoursVersion.objects.filter(statut="PUBLIEE", etapes__service__actif=False).values("parcours_id")


def services_sans_bouton(centre):
    """
    Services du centre sans bouton à la borne (30/11/2026) : par exemple créés
    dans l'administration. Ils n'apparaissent pas à la borne tant qu'aucun
    chemin ne mène à eux ; la page Borne les propose en un clic.
    """
    from parcours.models import ParcoursVersion

    servis = set()
    for version in ParcoursVersion.objects.filter(
            parcours__centre=centre, parcours__actif=True, statut="PUBLIEE").prefetch_related("etapes"):
        etapes = sorted(version.etapes.all(), key=lambda e: e.ordre)
        if etapes:
            servis.add(etapes[-1].service_id)
    return list(
        Service.objects.filter(centre=centre, actif=True, est_accueil=False, est_pharmacie=False)
        .exclude(pk__in=servis).order_by("ordre", "nom")
    )


@transaction.atomic
def ajouter_service_borne(centre, nom, lettre="", par_infirmerie=False, utilisateur=None):
    """Crée (ou reprend) le service, son parcours et la version publiée. Retourne le parcours."""
    nom = " ".join((nom or "").split())[:100]
    if not nom:
        raise ValidationError("Donnez le nom du service (ex. Kinésithérapie).")
    accueil = Service.objects.filter(centre=centre, est_accueil=True, actif=True).first()
    if accueil is None:
        raise ValidationError("Ce centre n'a pas de service d'accueil actif.")

    existant = parcours_du_nom(centre, nom)
    if existant is not None:
        if existant.actif and existant.visible_borne:
            raise ValidationError(f"« {nom} » est déjà proposé à la borne.")
        # Service retiré autrefois : on le remet tel qu'il était.
        existant.actif = existant.visible_borne = True
        existant.save(update_fields=["actif", "visible_borne", "date_modification"])
        proposer_sur_toutes_les_bornes(existant)
        return existant

    service = service_du_nom(centre, nom)   # « Medecin » reprend « Médecin », sans doublon
    if service is not None and (service.est_accueil or service.est_pharmacie):
        raise ValidationError("L'accueil et la pharmacie ne se choisissent pas à la borne.")
    if service is None:
        ordre = (Service.objects.filter(centre=centre).aggregate(m=Max("ordre"))["m"] or 0) + 1
        service = Service.objects.create(
            centre=centre, code=_code_libre(Service, centre, nom, 3), nom=nom, ordre=ordre,
        )
    elif not service.actif:
        service.actif = True
        service.save()

    return mettre_a_la_borne(service, lettre, par_infirmerie, utilisateur, accueil=accueil)


def verifier_mise_a_la_borne(centre, nom):
    """Raison pour laquelle « nom » ne peut pas recevoir un bouton à la borne, ou None."""
    if not Service.objects.filter(centre=centre, est_accueil=True, actif=True).exists():
        return "Ce centre n'a pas de service d'accueil actif."
    if parcours_du_nom(centre, nom) is not None:
        return f"Un bouton « {nom} » existe déjà à la borne (page Borne)."
    if not lettres_libres(centre):
        return "Plus aucune lettre libre pour les tickets."
    return None


@transaction.atomic
def mettre_a_la_borne(service, lettre="", par_infirmerie=False, utilisateur=None, accueil=None):
    """
    Bouton à la borne pour un service existant : parcours, lettre et chemin
    Accueil → (Infirmerie →) service publiés d'un coup. Utilisé par la page
    Borne et par la création d'un service dans l'administration (30/11/2026).
    """
    centre = service.centre
    nom = service.nom
    lettre = (lettre or "").strip().upper() or lettre_proposee(centre, nom)
    if not lettre or lettre not in lettres_libres(centre):
        libres = ", ".join(lettres_libres(centre)[:8])
        raise ValidationError(f"La lettre « {lettre} » est déjà utilisée par un autre service de la borne."
                              + (f" Lettres libres : {libres}… ou laissez la case vide." if libres else ""))

    ordre_borne = (Parcours.objects.filter(centre=centre).aggregate(m=Max("ordre_affichage"))["m"] or 0) + 1
    parcours = Parcours(
        centre=centre, code=_code_libre(Parcours, centre, nom, 20), prefixe=lettre,
        libelle_borne=nom[:Parcours._meta.get_field("libelle_borne").max_length], ordre_affichage=ordre_borne,
    )
    parcours.full_clean()
    parcours.save()

    publier_chemin(parcours, service, par_infirmerie, utilisateur, accueil=accueil)
    return parcours


@transaction.atomic
def publier_chemin(parcours, service, par_infirmerie=False, utilisateur=None, accueil=None):
    """
    Chemin du patient Accueil → (Infirmerie →) service, publié d'un coup
    (30/11/2026) : un parcours créé dans l'administration restait absent de
    la borne tant que ce chemin n'était pas fait en plusieurs étapes.
    """
    centre = parcours.centre
    accueil = accueil or Service.objects.filter(centre=centre, est_accueil=True, actif=True).first()
    if accueil is None:
        raise ValidationError("Ce centre n'a pas de service d'accueil actif.")
    if service.centre_id != centre.pk or not service.actif or service.est_accueil or service.est_pharmacie:
        raise ValidationError("Choisissez un service de soins de ce centre.")
    etapes = [accueil]
    infirmerie = service_infirmerie(centre) if par_infirmerie else None
    if infirmerie is not None and infirmerie.pk != service.pk:
        etapes.append(infirmerie)
    etapes.append(service)
    version = parcours.creer_brouillon()
    version.etapes.all().delete()   # brouillon éventuel commencé dans l'administration
    for ordre, etape in enumerate(etapes, start=1):
        EtapeParcours.objects.create(version=version, ordre=ordre, service=etape, file=file_pour_le_chemin(etape))
    version.publier(utilisateur)
    proposer_sur_toutes_les_bornes(parcours)
    return version
