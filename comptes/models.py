
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.core.exceptions import ValidationError


# Seuls les médecins reçoivent dans une salle annoncée à l'écran (« Ticket M 1,
# Médecin, Salle 1 ») ; aucun autre rôle n'a de salle (décision du 27/11/2026).
ROLES_AVEC_SALLE = ("Médecin",)

# Rôles qui n'ont accès qu'aux services cochés (audit du 02/12/2026) : sans
# service coché, un soignant n'a accès à aucun service (avant : à tous, accueil
# compris). Les autres rôles gardent « aucun service coché = tout le centre ».
ROLES_SERVICE_OBLIGATOIRE = ("Soignant",)


def sans_service_autorise(affectation):
    """Vrai si ce rôle exige un service coché (soignant)."""
    return bool(affectation is not None and affectation.groupe_id
                and affectation.groupe.name in ROLES_SERVICE_OBLIGATOIRE)


def salle_lisible(salle):
    """« 1 » → « Salle 1 » : annoncé « Médecin, Salle 1 » et non « Médecin, 1 » (audit du 02/12/2026)."""
    salle = " ".join((salle or "").split())
    return f"Salle {salle}" if salle.isdigit() else salle


def a_une_salle(affectation):
    return bool(affectation is not None and affectation.groupe_id and affectation.groupe.name in ROLES_AVEC_SALLE)


class Utilisateur(AbstractUser):
    """
    Compte utilisateur du personnel de SMIE FUNTOA.
    """

    class TypeCompte(models.TextChoices):
        # Deux niveaux d'administration (décision du 19/11/2026) :
        # - la plateforme entière (tous les centres) ;
        # - un centre (administration Django limitée à ses centres, via ses
        #   affectations avec le rôle « Administrateur de centre »).
        ADMINISTRATEUR = "ADMIN", "Administrateur de la plateforme"
        ADMIN_CENTRE = "ADMCENTRE", "Administrateur de centre"
        RESPONSABLE = "RESP", "Responsable"
        AGENT = "AGENT", "Agent"

    type_compte = models.CharField(
        max_length=10,
        choices=TypeCompte.choices,
        default=TypeCompte.AGENT,
    )

    telephone = models.CharField(
        max_length=20,
        blank=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._type_compte_initial = self.__dict__.get("type_compte")

    def clean(self):
        super().clean()
        # Identifiant stocké en minuscules : « Alice » et « alice » sont le même
        # compte. Message clair au lieu d'une erreur 500 (relecture du 23/11/2026).
        if self.username:
            identifiant = self.username.strip().lower()
            if Utilisateur.objects.filter(username=identifiant).exclude(pk=self.pk).exists():
                raise ValidationError({"username": "Un compte avec cet identifiant existe déjà."})

    def save(self, *args, **kwargs):
        # Identifiant unique stocké en minuscules.
        if self.username:
            self.username = self.username.strip().lower()
        # Les administrateurs ont accès à l'administration Django ; celui
        # d'un centre n'y voit que ses centres (core.admin.CentreAdminMixin).
        types_admin = (self.TypeCompte.ADMINISTRATEUR, self.TypeCompte.ADMIN_CENTRE)
        if self.type_compte in types_admin:
            self.is_staff = True
        elif self._type_compte_initial in types_admin and not self.is_superuser:
            # Ancien administrateur redevenu agent : plus d'accès à l'administration.
            self.is_staff = False
        self._type_compte_initial = self.__dict__.get("type_compte")

        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # Les comptes ne sont jamais supprimés : l'historique doit rester
        # rattaché à l'agent. Utiliser la désactivation (is_active=False).
        raise ValidationError(
            "Un compte utilisateur ne peut pas être supprimé : désactivez-le."
        )

    def __str__(self):
        return self.get_full_name() or self.username


class AffectationUtilisateur(models.Model):
    """
    Affectation d'un utilisateur à un centre.
    Un utilisateur peut avoir plusieurs affectations.
    """

    class RoleCentre(models.TextChoices):
        RESPONSABLE = "RESP", "Responsable"
        AGENT = "AGENT", "Agent"

    utilisateur = models.ForeignKey(
        "comptes.Utilisateur",
        on_delete=models.CASCADE,
        related_name="affectations",
    )

    centre = models.ForeignKey(
        "centres.Centre",
        on_delete=models.PROTECT,
        related_name="affectations_utilisateurs",
    )

    role = models.CharField(
        max_length=10,
        choices=RoleCentre.choices,
        default=RoleCentre.AGENT,
    )

    groupe = models.ForeignKey(
        "auth.Group",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="affectations",
        verbose_name="Rôle (groupe)",
        help_text="Rôle de l'agent dans ce centre (Accueil, Médecin...).",
    )

    permissions = models.ManyToManyField(
        "auth.Permission",
        blank=True,
        related_name="affectations",
        verbose_name="Permissions individuelles",
        help_text="Permissions ajoutées au rôle, pour ce centre uniquement.",
    )

    actif = models.BooleanField(
        default=True,
    )

    # Salle où se trouve l'agent (ex. « Salle 3 »), indiquée par le médecin à
    # sa connexion et annoncée à chacun de ses appels (décision du 21/11/2026).
    salle = models.CharField(
        max_length=50,
        blank=True,
        default="",
        db_default="",
        help_text="Salle annoncée à l'écran lors des appels de cet agent.",
    )

    date_creation = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ["centre", "utilisateur"]
        verbose_name = "Affectation utilisateur"
        verbose_name_plural = "Affectations utilisateurs"
        constraints = [
            models.UniqueConstraint(
                fields=["utilisateur", "centre"],
                name="unique_affectation_utilisateur_centre",
            ),
        ]

    def save(self, *args, **kwargs):
        # Pas de salle hors des médecins (27/11/2026) : elle serait annoncée à l'écran.
        if self.salle and not a_une_salle(self):
            self.salle = ""
            if kwargs.get("update_fields") is not None and "salle" not in kwargs["update_fields"]:
                kwargs["update_fields"] = list(kwargs["update_fields"]) + ["salle"]
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.utilisateur} - {self.centre} ({self.get_role_display()})"


class AffectationService(models.Model):
    """
    Services auxquels un utilisateur est affecté dans un centre.
    Sans restriction enregistrée, l'utilisateur peut accéder
    à tous les services de son centre.
    """

    affectation = models.ForeignKey(
        AffectationUtilisateur,
        on_delete=models.CASCADE,
        related_name="services_autorises",
    )

    service = models.ForeignKey(
        "centres.Service",
        on_delete=models.PROTECT,
        related_name="affectations_utilisateurs",
    )

    date_creation = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ["service__ordre", "service__nom"]
        verbose_name = "Service autorisé"
        verbose_name_plural = "Services autorisés"
        constraints = [
            models.UniqueConstraint(
                fields=["affectation", "service"],
                name="unique_service_par_affectation",
            ),
        ]

    def clean(self):
        super().clean()

        # Nouvelle affectation (inline de l'administration) : affectation_id est
        # encore vide, mais l'affectation est déjà rattachée (audit du 24/11/2026).
        try:
            affectation = self.affectation
        except AffectationUtilisateur.DoesNotExist:
            affectation = None
        if (
            affectation is not None
            and self.service_id
            and affectation.centre_id != self.service.centre_id
        ):
            raise ValidationError(
                "Le service doit appartenir au centre de l'affectation."
            )

    def __str__(self):
        return f"{self.affectation} - {self.service}"


def synchroniser_type_compte(utilisateur_id):
    """
    Agent ou administrateur de centre, déduit des affectations actives
    (audit du 02/12/2026). Avant, une affectation modifiée depuis « Centres et
    services des comptes » laissait l'ancien type. L'administrateur de la
    plateforme n'est jamais touché ici (c'est sa case qui décide).
    """
    compte = Utilisateur.objects.filter(pk=utilisateur_id).first()
    if compte is None or compte.type_compte == Utilisateur.TypeCompte.ADMINISTRATEUR:
        return
    voulu = (
        Utilisateur.TypeCompte.ADMIN_CENTRE
        if compte.affectations.filter(actif=True, groupe__name="Administrateur de centre").exists()
        else Utilisateur.TypeCompte.AGENT
    )
    if compte.type_compte != voulu:
        compte.type_compte = voulu
        compte.save()
