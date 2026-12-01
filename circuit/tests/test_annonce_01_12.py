"""01/12/2026 : annonce « Ticket M 1, Médecin, Salle 2 » (plus « M 0 0 1 »)."""

from django.test import SimpleTestCase

from circuit.annonce_vocale import numero_parle


class NumeroParleTests(SimpleTestCase):
    def test_nombres_sans_zeros(self):
        for numero, attendu in (("M001", "Ticket M 1"), ("D002", "Ticket D 2"), ("E012", "Ticket E 12"),
                                ("I100", "Ticket I 100"), ("A010", "Ticket A 10"), ("M999", "Ticket M 999")):
            self.assertEqual(numero_parle(numero), attendu, numero)
