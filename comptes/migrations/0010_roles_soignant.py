"""
01/12/2026 : Infirmerie, Dentiste et Échographie deviennent un seul rôle,
« Soignant » (mêmes droits). Les affectations existantes passent à Soignant ;
celles qui n'avaient aucun service coché reçoivent le service de leur ancien
rôle (sinon un soignant aurait accès à tous les services, et un ancien
infirmier ne pourrait plus remplacer l'accueil). Les anciens rôles restent
en base, vides. Rien n'est supprimé.
"""

from django.db import migrations
from django.db.models import Q

ANCIENS = {"Infirmerie": ("INF", "infirmerie"), "Dentiste": ("DEN", "dentiste"),
           "Échographie": ("ECH", "échographie")}


def vers_soignant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Affectation = apps.get_model("comptes", "AffectationUtilisateur")
    AffectationService = apps.get_model("comptes", "AffectationService")
    Service = apps.get_model("centres", "Service")

    groupes = {g.name: g for g in Group.objects.filter(name__in=ANCIENS)}
    if not groupes:
        return   # base neuve : initialiser_roles créera « Soignant »
    soignant, _ = Group.objects.get_or_create(name="Soignant")
    if not soignant.permissions.exists():
        modele = groupes.get("Infirmerie") or next(iter(groupes.values()))
        soignant.permissions.set(modele.permissions.all())
    for nom, groupe in groupes.items():
        code, libelle = ANCIENS[nom]
        for affectation in Affectation.objects.filter(groupe=groupe):
            if not AffectationService.objects.filter(affectation=affectation).exists():
                service = Service.objects.filter(centre_id=affectation.centre_id).filter(
                    Q(code__iexact=code) | Q(nom__iexact=libelle)).first()
                if service is not None:
                    AffectationService.objects.create(affectation=affectation, service=service)
            affectation.groupe = soignant
            affectation.save(update_fields=["groupe"])


class Migration(migrations.Migration):
    dependencies = [
        ("comptes", "0009_salle_de_l_agent"),
        ("centres", "0015_ecrans_services_affiches"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(vers_soignant, migrations.RunPython.noop),
    ]
