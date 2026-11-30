"""
30/11/2026 : deux écrans séparés allumés en même temps.
- « TV médecins » : appels du service Médecin seulement ;
- « TV salle » : tous les autres appels (accueil, infirmerie, dentiste…), sans le médecin.
Les agents appellent en même temps ; chaque écran ne montre que ses appels.
"""

from django.test import Client
from django.urls import reverse

from centres.models import EcranAffichage, Service
from circuit import services
from circuit.models import Appel
from circuit.views_postes import appels_ecran

from .base import maintenant_plus
from .test_vues import BaseVues


class EcransSeparesTests(BaseVues):
    def setUp(self):
        super().setUp()
        d = self.d
        self.infirmier = d.agent("inf1", "Infirmerie", ["INF"])
        self.medecin2 = d.agent("med2", "Médecin", ["MED"])
        self.dentiste = d.agent("den1", "Dentiste", ["DEN"])
        centre = d.centre
        self.tv_medecins = EcranAffichage.objects.create(centre=centre, code="E-MED", libelle="TV médecins")
        self.tv_medecins.services.set([d.svc["MED"]])
        self.tv_salle = EcranAffichage.objects.create(centre=centre, code="E-SALLE", libelle="TV salle")
        self.tv_salle.services.set(Service.objects.filter(centre=centre, actif=True).exclude(pk=d.svc["MED"].pk))

    # --- outils -------------------------------------------------------------
    def patient_au_medecin(self):
        """Ticket M : accueil, puis infirmerie, puis il attend le médecin."""
        ticket = self.d.ticket("M")
        self.d.accueillir(ticket, self.accueil)
        self.d.traiter(ticket, "INF", self.infirmier)
        self.assertEqual(self.d.entree(ticket).file.service.code, "MED")
        return ticket

    def patient_en(self, prefixe, code_service):
        ticket = self.d.ticket(prefixe)
        self.d.accueillir(ticket, self.accueil)
        self.assertEqual(self.d.entree(ticket).file.service.code, code_service)
        return ticket

    def poste(self, agent):
        """Navigateur d'un agent (chacun le sien, comme dans le centre)."""
        client = Client()
        client.force_login(agent)
        session = client.session
        from centres.access import SESSION_CENTRE_KEY

        session[SESSION_CENTRE_KEY] = self.d.centre.pk
        session["salle_indiquee"] = self.d.centre.pk
        session.save()
        return client

    def appeler_suivant(self, client, code_service):
        service = self.d.svc[code_service]
        reponse = client.post(reverse("circuit:guichet_action", args=[service.pk, "appeler"]),
                              {"file": service.file_par_defaut().pk})
        self.assertIn(reponse.status_code, (200, 302), reponse.content[:300])

    def numeros(self, ecran):
        en_cours, precedents = appels_ecran(self.d.centre, 8, list(ecran.services.all()))
        return {a.numero_ticket for a in en_cours}, {a.numero_ticket for a in precedents}

    def verifier_separation(self):
        """Chaque TV ne montre que ses services, en cours comme précédents."""
        med = self.d.svc["MED"].pk
        en_cours, precedents = appels_ecran(self.d.centre, 50, list(self.tv_medecins.services.all()))
        self.assertTrue(all(a.service_id == med for a in en_cours + precedents))
        en_cours, precedents = appels_ecran(self.d.centre, 50, list(self.tv_salle.services.all()))
        self.assertFalse(any(a.service_id == med for a in en_cours + precedents))

    def page_ecran(self, ecran):
        """Partie « appels en cours » de ce que reçoit la TV (sans « Appels précédents »)."""
        page = self.client.get(reverse("circuit:ecran_salle_appels", args=[self.d.centre.code]),
                               {"affichage": ecran.pk}).content.decode()
        return page.split('class="historique-appels"')[0]

    # --- essais -------------------------------------------------------------
    def test_deux_medecins_et_les_autres_appellent_en_meme_temps(self):
        m1, m2 = self.patient_au_medecin(), self.patient_au_medecin()
        dent = self.patient_en("D", "DEN")
        inf = self.d.ticket("I")
        self.d.accueillir(inf, self.accueil)
        acc = self.d.ticket("E")          # attend à l'accueil

        # Tout le monde appelle dans la même seconde.
        self.appeler_suivant(self.poste(self.medecin), "MED")
        self.appeler_suivant(self.poste(self.medecin2), "MED")
        self.appeler_suivant(self.poste(self.dentiste), "DEN")
        self.appeler_suivant(self.poste(self.infirmier), "INF")
        self.appeler_suivant(self.poste(self.accueil), "ACC")

        # Les deux médecins ont chacun un patient différent.
        appels_med = Appel.objects.filter(service=self.d.svc["MED"])
        self.assertEqual({a.ticket_id for a in appels_med}, {m1.pk, m2.pk})
        self.assertEqual(len({a.entree.agent_id for a in appels_med}), 2)

        en_cours_med, _ = self.numeros(self.tv_medecins)
        en_cours_salle, _ = self.numeros(self.tv_salle)
        self.assertEqual(en_cours_med, {m1.numero, m2.numero})                 # les deux en même temps
        self.assertEqual(en_cours_salle, {dent.numero, inf.numero, acc.numero})
        self.assertFalse(en_cours_med & en_cours_salle)                        # rien en double

        # Même chose dans ce que reçoivent vraiment les deux TV.
        page_med, page_salle = self.page_ecran(self.tv_medecins), self.page_ecran(self.tv_salle)
        for numero in (m1.numero, m2.numero):
            self.assertIn(numero, page_med)
            self.assertNotIn(numero, page_salle)
        for numero in (dent.numero, inf.numero, acc.numero):
            self.assertIn(numero, page_salle)
            self.assertNotIn(numero, page_med)
        self.verifier_separation()

    def test_le_medecin_termine_l_appel_passe_en_precedents_sur_sa_tv_seulement(self):
        m1, m2 = self.patient_au_medecin(), self.patient_au_medecin()
        self.appeler_suivant(self.poste(self.medecin), "MED")
        self.appeler_suivant(self.poste(self.medecin2), "MED")
        entree = self.d.entree(m1)
        services.prendre_en_charge(entree, entree.agent)
        services.terminer(entree, entree.agent)
        en_cours, precedents = self.numeros(self.tv_medecins)
        self.assertEqual(en_cours, {m2.numero})
        self.assertIn(m1.numero, precedents)
        self.assertNotIn(m1.numero, self.numeros(self.tv_salle)[0])
        self.verifier_separation()   # M001 n'apparaît sur la TV salle qu'avec l'accueil ou l'infirmerie

    def test_patient_qui_passe_de_l_infirmerie_au_medecin_change_de_tv(self):
        ticket = self.d.ticket("M")
        self.d.accueillir(ticket, self.accueil)
        self.appeler_suivant(self.poste(self.infirmier), "INF")
        self.assertIn(ticket.numero, self.numeros(self.tv_salle)[0])           # appelé à l'infirmerie : TV salle
        self.assertNotIn(ticket.numero, self.numeros(self.tv_medecins)[0])
        entree = self.d.entree(ticket)
        services.prendre_en_charge(entree, self.infirmier)
        services.terminer(entree, self.infirmier)
        with maintenant_plus(15):
            self.appeler_suivant(self.poste(self.medecin), "MED")
            self.assertIn(ticket.numero, self.numeros(self.tv_medecins)[0])    # appelé au médecin : TV médecins
            self.assertNotIn(ticket.numero, self.numeros(self.tv_salle)[0])

    def test_rappel_par_le_medecin_reste_sur_sa_tv(self):
        m1 = self.patient_au_medecin()
        poste = self.poste(self.medecin)
        self.appeler_suivant(poste, "MED")
        entree = self.d.entree(m1)
        with maintenant_plus(15):          # 10 secondes minimum entre deux appels
            services.rappeler(entree, self.medecin)
            en_cours, _ = self.numeros(self.tv_medecins)
            self.assertEqual(en_cours, {m1.numero})                             # un seul affichage, pas deux
            self.assertNotIn(m1.numero, self.numeros(self.tv_salle)[0])

    def test_beaucoup_d_appels_en_meme_temps(self):
        # 4 patients au médecin, 2 médecins : chacun n'en tient qu'un à la fois.
        tickets = [self.patient_au_medecin() for _ in range(4)]
        for agent in (self.medecin, self.medecin2, self.medecin):
            self.appeler_suivant(self.poste(agent), "MED")
        en_cours, _ = self.numeros(self.tv_medecins)
        self.assertEqual(len(en_cours), 2)
        self.assertTrue(en_cours <= {t.numero for t in tickets})
        self.assertFalse(self.numeros(self.tv_salle)[0] & en_cours)

    def test_ecran_sans_reglage_montre_tout(self):
        m1 = self.patient_au_medecin()
        dent = self.patient_en("D", "DEN")
        self.appeler_suivant(self.poste(self.medecin), "MED")
        self.appeler_suivant(self.poste(self.dentiste), "DEN")
        en_cours, _ = appels_ecran(self.d.centre, 8)
        self.assertTrue({m1.numero, dent.numero} <= {a.numero_ticket for a in en_cours})
