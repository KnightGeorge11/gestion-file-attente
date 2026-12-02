"""
Suppression en cascade par l'administrateur de la plateforme (décision du
01/12/2026) : supprimer un ticket, un service, un parcours, une version…
supprime aussi tout ce qui en dépend (passages, appels, suivi…). Définitif.

Limite gardée : le journal d'audit reste protégé (ni modifié ni effacé). Un
objet qui y est relié (un compte qui s'est connecté, un centre) ne peut donc
pas être supprimé : on le désactive.
"""

from collections import Counter

from django.core.exceptions import ValidationError
from django.db import connection, models, transaction

JOURNAL = "audit.JournalAudit"


def _liens_m2m(obj):
    """Tables de liaison « plusieurs à plusieurs » qui pointent vers cet objet."""
    for champ in obj._meta.many_to_many:
        yield champ.remote_field.through, champ.m2m_field_name()
    for rel in obj._meta.related_objects:
        if rel.many_to_many:
            yield rel.field.remote_field.through, rel.field.m2m_reverse_field_name()


def plan(objs):
    """
    Tout ce qui sera supprimé (enfants d'abord), les champs à remettre à vide
    (relations « SET_NULL ») et les blocages (journal d'audit).
    """
    vus, ordre, a_vider, blocages = set(), [], [], []

    def ticket_de(obj):
        """Ticket auquel appartient ce suivi (passage, appel, entrée de file…), ou None."""
        if obj._meta.label == "circuit.Ticket" or not obj._meta.label.startswith("circuit."):
            return None
        for chemin in ("ticket", "passage__ticket", "entree__passage__ticket"):
            objet, ok = obj, True
            for attribut in chemin.split("__"):
                if not hasattr(objet, f"{attribut}_id"):
                    ok = False
                    break
                objet = getattr(objet, attribut)
            if ok and objet is not None:
                return objet
        return None

    def visiter(obj):
        # Cohérence : un ticket qui perd un passage, un appel… est supprimé en entier.
        ticket = ticket_de(obj)
        if ticket is not None and (ticket._meta.label, ticket.pk) not in vus:
            visiter(ticket)
        cle = (obj._meta.label, obj.pk)
        if cle in vus:
            return
        vus.add(cle)
        for rel in obj._meta.related_objects:
            if not (rel.one_to_many or rel.one_to_one):
                continue
            enfants = rel.related_model._base_manager.filter(**{rel.field.name: obj.pk})
            if rel.related_model._meta.label == JOURNAL:
                if enfants.exists():
                    blocages.append(f"« {obj} » apparaît dans le journal d'audit, qui reste protégé : "
                                    "il ne peut pas être supprimé. Désactivez-le plutôt.")
                continue
            if rel.on_delete is models.SET_NULL or (
                    rel.field.null and not rel.related_model._meta.label.startswith("circuit.")):
                # Lien facultatif : on le vide, on ne supprime pas ce qui pointe
                # (audit du 02/12/2026 : supprimer l'« agent désigné » d'un service
                # supprimait le service, ses files, ses parcours et ses tickets).
                # Le suivi des tickets (circuit) reste supprimé ticket entier.
                if enfants.exists():
                    a_vider.append((rel.related_model, rel.field.name, obj.pk))
                continue
            for enfant in enfants.iterator():
                visiter(enfant)
        ordre.append(obj)

    for obj in objs:
        visiter(obj)
    # Cohérence : une version de parcours qui ne garderait que l'accueil est supprimée
    # (avec ses tickets) ; sinon son chemin raccourcit simplement.
    from parcours.models import EtapeParcours, ParcoursVersion

    while True:
        etapes_supprimees = {o.pk for o in ordre if isinstance(o, EtapeParcours)}
        a_supprimer = [
            v for v in ParcoursVersion.objects.filter(etapes__pk__in=etapes_supprimees).distinct()
            if ("parcours.ParcoursVersion", v.pk) not in vus
            and v.etapes.exclude(pk__in=etapes_supprimees).exclude(service__est_accueil=True).count() == 0
        ]
        if not a_supprimer:
            break
        for version in a_supprimer:
            visiter(version)
    blocages += droits_manquants(ordre, a_vider)
    return ordre, a_vider, blocages


def droits_manquants(ordre, a_vider=()):
    """
    Tables que le compte de la base ne peut pas vider ou modifier (01/12/2026).
    Sur le serveur, l'hébergeur retire à l'application le droit de supprimer le
    suivi des tickets : on refuse alors proprement au lieu d'une erreur 500.
    Vérifie aussi les tables de liaison et les liens à vider (audit du 02/12/2026).
    """
    besoins = {}
    for obj in ordre:
        besoins.setdefault((obj._meta.db_table, "DELETE"), obj._meta.verbose_name_plural)
        for liaison, _nom in _liens_m2m(obj):
            besoins.setdefault((liaison._meta.db_table, "DELETE"), obj._meta.verbose_name_plural)
    for modele, _champ, _pk in a_vider:
        besoins.setdefault((modele._meta.db_table, "UPDATE"), modele._meta.verbose_name_plural)
    manquants = []
    with connection.cursor() as curseur:
        for (table, droit), nom in besoins.items():
            curseur.execute("SELECT has_table_privilege(current_user, %s, %s)", [table, droit])
            if not curseur.fetchone()[0]:
                verbe = "supprimés" if droit == "DELETE" else "modifiés"
                message = (f"Les {nom} ne peuvent pas être {verbe} sur ce serveur : la base ne le permet pas "
                           "(droits réglés par l'hébergeur). Rien n'a été supprimé.")
                if message not in manquants:
                    manquants.append(message)
    return manquants


def resume(ordre):
    """{« Tickets » : 3, « Passages » : 7, …} pour la page de confirmation."""
    return dict(Counter(str(o._meta.verbose_name_plural) for o in ordre))


def supprimer_en_cascade(objs, utilisateur=None, request=None):
    """Supprime les objets et tout ce qui en dépend ; renvoie le résumé. Refuse si le journal d'audit est concerné."""
    from audit.journal import _ip
    from audit.models import JournalAudit

    objs = list(objs)
    ordre, a_vider, blocages = plan(objs)
    if blocages:
        raise ValidationError(blocages)
    bilan = resume(ordre)
    details = ", ".join(f"{n} {nom}" for nom, n in bilan.items())
    centres_supprimes = {o.pk for o in ordre if o._meta.label == "centres.Centre"}
    with transaction.atomic():
        # Trace dans le journal d'audit, avant la suppression (le centre doit encore exister).
        for obj in objs:
            centre_id = obj.pk if obj._meta.label == "centres.Centre" else getattr(obj, "centre_id", None)
            JournalAudit.objects.create(
                utilisateur=utilisateur if getattr(utilisateur, "is_authenticated", False) else None,
                action=JournalAudit.Action.SUPPRESSION,
                centre_id=None if centre_id in centres_supprimes else centre_id,
                objet_type=f"{obj._meta.app_label}.{obj._meta.model_name}",
                objet_id=str(obj.pk), objet_libelle=str(obj)[:255],
                details={"suppression_en_cascade": details},
                adresse_ip=_ip(request),
            )
        with connection.cursor() as curseur:
            # Seule façon d'effacer le suivi des tickets (déclencheur « ajout seulement »).
            curseur.execute("SET LOCAL gfa.suppression_cascade = 'oui'")
        for modele, champ, pk in a_vider:
            modele._base_manager.filter(**{champ: pk}).update(**{champ: None})
        par_modele = {}
        for obj in ordre:
            for liaison, nom in _liens_m2m(obj):
                liaison._base_manager.filter(**{nom: obj.pk})._raw_delete(liaison._base_manager.db)
            par_modele.setdefault(type(obj), []).append(obj.pk)
        # Les clés étrangères sont vérifiées à la fin de la transaction : l'ordre importe peu.
        for modele, pks in par_modele.items():
            modele._base_manager.filter(pk__in=pks)._raw_delete(modele._base_manager.db)
        with connection.cursor() as curseur:
            curseur.execute("SET LOCAL gfa.suppression_cascade = 'non'")
    return bilan
