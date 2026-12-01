"""
01/12/2026 : l'administrateur de la plateforme modifie et supprime tout (sauf
le journal d'audit). Suppression en cascade définitive ; versions publiées
modifiables ; le suivi des tickets reste en ajout seulement en dehors de la
suppression en cascade.
"""

from django.db import DatabaseError, transaction
from django.urls import reverse

from audit.models import JournalAudit
from centres.models import Centre, Service
from circuit.models import Appel, EntreeFile, Evenement, Passage, Ticket
from comptes.models import Utilisateur
from parcours.models import Parcours
from parcours.simple import circuit

from .test_vues import BaseVues


class PouvoirsPlateformeTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.plateforme = Utilisateur.objects.create_user(
            "chef_plateforme", password="mot-de-passe-1", type_compte=Utilisateur.TypeCompte.ADMINISTRATEUR)
        self.client.force_login(self.plateforme)

    def ticket_traite(self, prefixe="M"):
        ticket = self.d.ticket(prefixe)
        self.d.accueillir(ticket, self.accueil)
        return ticket

    def supprimer(self, nom_admin, obj):
        return self.client.post(reverse(f"admin:{nom_admin}_delete", args=[obj.pk]), {"post": "yes"}, follow=True)

    # --- tickets ---------------------------------------------------------------
    def test_supprimer_un_ticket_avec_tout_son_suivi(self):
        ticket = self.ticket_traite()
        self.assertTrue(Evenement.objects.filter(ticket=ticket).exists())
        page = self.client.get(reverse("admin:circuit_ticket_delete", args=[ticket.pk]))
        self.assertContains(page, "Suppression en cascade")
        self.supprimer("circuit_ticket", ticket)
        self.assertFalse(Ticket.objects.filter(pk=ticket.pk).exists())
        for modele in (Passage, EntreeFile, Appel, Evenement):
            self.assertFalse(modele.objects.filter(**{
                "ticket": ticket.pk} if modele in (Passage, Appel, Evenement) else {"passage__ticket": ticket.pk}
            ).exists(), modele)
        self.assertTrue(JournalAudit.objects.filter(action="SUPPRESSION", objet_id=str(ticket.pk),
                                                    objet_type="circuit.ticket").exists())

    def test_numero_non_reutilise(self):
        premier = self.ticket_traite()
        numero = premier.numero
        self.supprimer("circuit_ticket", premier)
        self.assertNotEqual(self.d.ticket("M").numero, numero)

    def test_modifier_un_ticket(self):
        ticket = self.ticket_traite()
        page = self.client.get(reverse("admin:circuit_ticket_change", args=[ticket.pk]))
        self.assertContains(page, 'name="_save"')

    def test_le_suivi_reste_en_ajout_seulement_hors_cascade(self):
        ticket = self.ticket_traite()
        with self.assertRaises(DatabaseError), transaction.atomic():
            Evenement.objects.filter(ticket=ticket)._raw_delete(Evenement.objects.db)
        with self.assertRaises(DatabaseError), transaction.atomic():
            Evenement.objects.filter(ticket=ticket).update(type="APPEL")

    # --- cascade ---------------------------------------------------------------
    def test_supprimer_un_service_avec_ses_tickets(self):
        ticket = self.ticket_traite("D")
        dentiste = self.d.svc["DEN"]
        reponse = self.supprimer("centres_service", dentiste)
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(Service.objects.filter(pk=dentiste.pk).exists())
        self.assertFalse(Ticket.objects.filter(pk=ticket.pk).exists())     # passé par le Dentiste : supprimé en entier
        self.assertIsNone(self.d.parcours["D"].version_publiee())        # il ne restait que l'accueil

    def test_service_supprime_raccourcit_les_autres_chemins(self):
        en_route = self.ticket_traite("M")                                # attend à l'infirmerie, pas encore à l'écho
        from parcours.simple import publier_nouveau_chemin

        publier_nouveau_chemin(self.d.parcours["E"], [self.d.svc["INF"].pk, self.d.svc["ECH"].pk])
        self.supprimer("centres_service", self.d.svc["ECH"])
        self.assertEqual(circuit(self.d.parcours["E"]), f"{self.d.svc['ACC'].nom} → {self.d.svc['INF'].nom}")
        self.assertTrue(Ticket.objects.filter(pk=en_route.pk).exists())  # jamais passé par l'écho : gardé

    def test_supprimer_un_parcours_publie_avec_ses_tickets(self):
        ticket = self.ticket_traite("E")
        echo = self.d.parcours["E"]
        self.supprimer("parcours_parcours", echo)
        self.assertFalse(Parcours.objects.filter(pk=echo.pk).exists())
        self.assertFalse(Ticket.objects.filter(pk=ticket.pk).exists())

    def test_supprimer_une_version_publiee(self):
        version = self.d.parcours["I"].version_publiee()
        self.supprimer("parcours_parcoursversion", version)
        self.assertIsNone(self.d.parcours["I"].version_publiee())

    def test_compte_ou_centre_du_journal_d_audit_proteges(self):
        JournalAudit.objects.create(utilisateur=self.medecin, action="CONNEXION")
        page = self.client.get(reverse("admin:comptes_utilisateur_delete", args=[self.medecin.pk]))
        self.assertContains(page, "journal d")
        self.supprimer("comptes_utilisateur", self.medecin)
        self.assertTrue(Utilisateur.objects.filter(pk=self.medecin.pk).exists())
        JournalAudit.objects.create(centre=self.b.centre, action="CONNEXION")
        self.supprimer("centres_centre", self.b.centre)
        self.assertTrue(Centre.objects.filter(pk=self.b.centre.pk).exists())

    def test_jamais_son_propre_compte_ni_le_journal(self):
        self.assertEqual(self.client.get(reverse("admin:comptes_utilisateur_delete",
                                                 args=[self.plateforme.pk])).status_code, 403)
        entree = JournalAudit.objects.create(action="CONNEXION")
        self.assertEqual(self.client.get(reverse("admin:audit_journalaudit_delete",
                                                 args=[entree.pk])).status_code, 403)

    def test_l_administrateur_de_centre_ne_supprime_pas_les_tickets(self):
        ticket = self.ticket_traite()
        admin_centre = self.d.agent("adm_c", "Administrateur de centre")
        admin_centre.type_compte = Utilisateur.TypeCompte.ADMIN_CENTRE
        admin_centre.save()
        self.client.force_login(admin_centre)
        # Il n'entre même pas dans l'administration (renvoyé à la connexion) : le ticket reste.
        self.client.post(reverse("admin:circuit_ticket_delete", args=[ticket.pk]), {"post": "yes"})
        self.assertTrue(Ticket.objects.filter(pk=ticket.pk).exists())

    # --- versions publiées -----------------------------------------------------
    def _donnees_version(self, version):
        page = self.client.get(reverse("admin:parcours_parcoursversion_change", args=[version.pk]))
        donnees = {}
        formulaire = page.context["adminform"].form
        for nom in formulaire.fields:
            valeur = formulaire[nom].value()
            if valeur is not None:
                donnees[nom] = valeur
        for inline in page.context["inline_admin_formsets"]:
            fs = inline.formset
            donnees.update({f"{fs.prefix}-TOTAL_FORMS": len(fs.forms), f"{fs.prefix}-INITIAL_FORMS": fs.initial_form_count(),
                            f"{fs.prefix}-MIN_NUM_FORMS": 0, f"{fs.prefix}-MAX_NUM_FORMS": 1000})
            for f in fs.forms:
                for nom in f.fields:
                    valeur = f[nom].value()
                    if valeur not in (None, False):
                        donnees[f"{f.prefix}-{nom}"] = valeur
        return donnees, page.context["inline_admin_formsets"][0].formset

    def test_modifier_les_etapes_d_une_version_publiee(self):
        version = self.d.parcours["M"].version_publiee()
        donnees, fs = self._donnees_version(version)
        infirmerie = next(f for f in fs.forms if f.instance.service.code == "INF")
        donnees[f"{infirmerie.prefix}-DELETE"] = "on"
        reponse = self.client.post(reverse("admin:parcours_parcoursversion_change", args=[version.pk]), donnees)
        self.assertEqual(reponse.status_code, 302, reponse.content[:2000])
        self.assertEqual(circuit(self.d.parcours["M"]), f"{self.d.svc['ACC'].nom} → {self.d.svc['MED'].nom}")

    def test_version_publiee_garde_l_accueil_en_premier(self):
        version = self.d.parcours["M"].version_publiee()
        donnees, fs = self._donnees_version(version)
        accueil = next(f for f in fs.forms if f.instance.service.est_accueil)
        donnees[f"{accueil.prefix}-DELETE"] = "on"
        reponse = self.client.post(reverse("admin:parcours_parcoursversion_change", args=[version.pk]), donnees)
        self.assertContains(reponse, "La première étape doit rester l")

    def test_serveur_sans_droit_de_suppression_du_suivi_refus_propre(self):
        # Sur le serveur, l'hébergeur retire à l'application le droit DELETE sur le suivi
        # des tickets (REVOKE) : la page refuse proprement au lieu d'une erreur 500.
        from django.db import connection

        ticket = self.ticket_traite()
        with connection.cursor() as curseur:
            curseur.execute("REVOKE DELETE ON circuit_evenement FROM CURRENT_USER")
        page = self.client.get(reverse("admin:circuit_ticket_delete", args=[ticket.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "la base ne le permet pas")
        reponse = self.client.post(reverse("admin:circuit_ticket_delete", args=[ticket.pk]), {"post": "yes"})
        self.assertNotEqual(reponse.status_code, 500)
        self.assertTrue(Ticket.objects.filter(pk=ticket.pk).exists())
