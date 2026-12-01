"""
01/12/2026 : chemins du patient personnalisés, testés de bout en bout avec le
vrai moteur, dans les deux fonctionnements d'un centre :
- « l'accueil délivre les tickets » (réglage par défaut, celui de mediflow) :
  le patient va directement au premier service après l'accueil ;
- borne libre-service : le patient passe d'abord par la file de l'accueil.
Chaque essai déroule le patient étape par étape et vérifie l'ordre réel.
"""

from centres.models import Service
from circuit import services
from circuit.models import EntreeFile, Passage
from parcours.models import Parcours
from parcours.simple import circuit, mettre_a_la_borne, publier_nouveau_chemin

from .base import maintenant_plus
from .test_vues import BaseVues

RAPPORT = []


class CheminsVariesTests(BaseVues):
    accueil_delivre = True

    def setUp(self):
        super().setUp()
        d = self.d
        d.centre.accueil_delivre_tickets = self.accueil_delivre
        d.centre.save()
        self.kine = Service.objects.create(centre=d.centre, code="KIN", nom="Kinésithérapie", ordre=50)
        self.agents = {
            "INF": d.agent("inf_c", "Infirmerie", ["INF"]),
            "MED": self.medecin,
            "DEN": d.agent("den_c", "Dentiste", ["DEN"]),
            "ECH": d.agent("ech_c", "Échographie", ["ECH"]),
            "KIN": d.agent("kin_c", "Infirmerie", ["KIN"]),
            "PHA": self.pharma,
        }
        d.svc["KIN"] = self.kine

    # --- outils ----------------------------------------------------------------
    def chemin(self, parcours, *codes):
        publier_nouveau_chemin(parcours, [self.d.svc[c].pk for c in codes])
        return circuit(parcours)

    def entree_ouverte(self, ticket):
        return EntreeFile.objects.filter(passage__ticket=ticket,
                                         statut__in=["EN_ATTENTE", "APPELE", "EN_COURS"]).first()

    def derouler(self, ticket, pharmacie_apres=None, motif=""):
        """Fait passer le patient partout où le moteur l'envoie ; renvoie les services visités."""
        for _ in range(12):
            entree = self.entree_ouverte(ticket)
            if entree is None:
                break
            code = entree.file.service.code
            if entree.file.service.suspendu:
                break   # service en pause : le patient attend la reprise (on ne peut pas l'appeler)
            if code == "ACC":
                self.d.accueillir(ticket, self.accueil)
                continue
            agent = self.agents[code]
            with maintenant_plus(0):
                services.appeler(entree.file, agent, entree=entree)
                services.prendre_en_charge(entree, agent)
                services.terminer(entree, agent, transferer_pharmacie=(code == pharmacie_apres),
                                  motif=motif if code == pharmacie_apres else "")
        ticket.refresh_from_db()
        visites = [p.service.nom for p in Passage.objects.filter(ticket=ticket).select_related("service")
                   .order_by("date_arrivee", "pk")]
        return visites, ticket.get_statut_display()

    def noter(self, titre, chemin, visites, statut):
        mode = "accueil délivre" if self.accueil_delivre else "borne libre"
        RAPPORT.append(f"[{mode}] {titre} | chemin : {chemin} | visité : {' → '.join(visites)} | ticket : {statut}")

    def nom(self, code):
        return self.d.svc[code].nom

    def debut(self):
        return [] if self.accueil_delivre else [self.nom("ACC")]

    # --- chemins ---------------------------------------------------------------
    def test_1_une_seule_etape(self):
        parcours = mettre_a_la_borne(self.kine)
        ticket = services.emettre_ticket(self.d.centre, "EXTERNE", parcours=parcours)
        visites, statut = self.derouler(ticket)
        self.noter("Une étape (Kinésithérapie)", circuit(parcours), visites, statut)
        self.assertEqual(visites, self.debut() + ["Kinésithérapie"])
        self.assertEqual(statut, "Terminé")

    def test_2_chemin_trello_m(self):
        ticket = self.d.ticket("M")
        visites, statut = self.derouler(ticket)
        self.noter("Trello M, inchangé", circuit(self.d.parcours["M"]), visites, statut)
        self.assertEqual(visites, self.debut() + [self.nom("INF"), self.nom("MED")])

    def test_3_ordre_inverse(self):
        c = self.chemin(self.d.parcours["M"], "MED", "INF")
        visites, statut = self.derouler(self.d.ticket("M"))
        self.noter("Ordre inversé (Médecin avant Infirmerie)", c, visites, statut)
        self.assertEqual(visites, self.debut() + [self.nom("MED"), self.nom("INF")])
        self.assertEqual(statut, "Terminé")

    def test_4_trois_etapes(self):
        c = self.chemin(self.d.parcours["M"], "INF", "MED", "ECH")
        visites, statut = self.derouler(self.d.ticket("M"))
        self.noter("Trois étapes", c, visites, statut)
        self.assertEqual(visites, self.debut() + [self.nom("INF"), self.nom("MED"), self.nom("ECH")])

    def test_5_pharmacie_a_la_fin(self):
        visites, statut = self.derouler(self.d.ticket("M"), pharmacie_apres="MED")
        self.noter("Médecin envoie à la pharmacie", circuit(self.d.parcours["M"]), visites, statut)
        self.assertEqual(visites[-1], self.nom("PHA"))
        self.assertEqual(statut, "Terminé")

    def test_6_pharmacie_au_milieu_saute_la_suite(self):
        c = self.chemin(self.d.parcours["M"], "INF", "MED", "ECH")
        visites, statut = self.derouler(self.d.ticket("M"), pharmacie_apres="INF", motif="Traitement seul")
        self.noter("Pharmacie dès l'infirmerie (motif)", c, visites, statut)
        self.assertEqual(visites, self.debut() + [self.nom("INF"), self.nom("PHA")])   # Médecin et Écho sautés
        self.assertEqual(statut, "Terminé")

    def test_7_dentiste_avec_infirmerie_et_quota(self):
        c = self.chemin(self.d.parcours["D"], "INF", "DEN")
        visites, statut = self.derouler(self.d.ticket("D"))
        self.noter("Dentiste précédé de l'infirmerie (quota)", c, visites, statut)
        self.assertEqual(visites, self.debut() + [self.nom("INF"), self.nom("DEN")])
        self.assertEqual(statut, "Terminé")

    def test_8_changement_pendant_qu_un_patient_est_en_route(self):
        ancien = self.d.ticket("M")
        if not self.accueil_delivre:
            self.d.accueillir(ancien, self.accueil)
        c = self.chemin(self.d.parcours["M"], "ECH")                   # nouveau chemin publié entre-temps
        nouveau = self.d.ticket("M")
        visites_ancien, _ = self.derouler(ancien)
        visites_nouveau, _ = self.derouler(nouveau)
        self.noter("Ancien ticket après changement", "ancien : Accueil → Infirmerie → Médecin",
                   visites_ancien, "Terminé")
        self.noter("Nouveau ticket après changement", c, visites_nouveau, "Terminé")
        self.assertEqual(visites_ancien[-2:], [self.nom("INF"), self.nom("MED")])      # garde son chemin
        self.assertEqual(visites_nouveau[-1:], [self.nom("ECH")])

    def test_9_service_en_pause_dans_le_chemin(self):
        c = self.chemin(self.d.parcours["M"], "INF", "ECH")
        echo = self.d.svc["ECH"]
        echo.suspendu = True
        echo.save()
        ticket = self.d.ticket("M")
        visites, statut = self.derouler(ticket)
        entree = self.entree_ouverte(ticket)
        self.noter("Échographie en pause", c, visites,
                   f"{statut}, attend à {entree.file.service.nom if entree else '—'}")
        self.assertEqual(entree.file.service, echo)                    # il attend la reprise
        echo.suspendu = False
        echo.save()
        visites, statut = self.derouler(ticket)
        self.assertEqual(statut, "Terminé")


class CheminsBorneLibreTests(CheminsVariesTests):
    accueil_delivre = False


def tearDownModule():
    print("\nRAPPORT DES CHEMINS\n" + "\n".join(sorted(RAPPORT)))
