"""
01/12/2026 : l'administrateur de la plateforme peut supprimer en cascade (un
ticket, un service, un parcours… avec tout leur suivi). Le suivi des tickets
(circuit_evenement) reste en « ajout seulement » : la suppression n'est
acceptée que lorsque l'application la demande explicitement dans la même
transaction (core.suppression). Toute modification reste refusée.
Le journal d'audit garde sa propre protection, inchangée.
"""

from django.db import migrations

SQL = """
CREATE OR REPLACE FUNCTION refuser_modification_evenement()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' AND current_setting('gfa.suppression_cascade', true) = 'oui' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'Historique en ajout seulement : % refusé sur %', TG_OP, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS circuit_evenement_ajout_seulement ON circuit_evenement;
CREATE TRIGGER circuit_evenement_ajout_seulement
BEFORE UPDATE OR DELETE ON circuit_evenement
FOR EACH ROW EXECUTE FUNCTION refuser_modification_evenement();
"""

SQL_INVERSE = """
DROP TRIGGER IF EXISTS circuit_evenement_ajout_seulement ON circuit_evenement;
CREATE TRIGGER circuit_evenement_ajout_seulement
BEFORE UPDATE OR DELETE ON circuit_evenement
FOR EACH ROW EXECUTE FUNCTION refuser_modification_historique();
DROP FUNCTION IF EXISTS refuser_modification_evenement();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("circuit", "0005_reservation_par_la_borne"),
    ]

    operations = [
        migrations.RunSQL(SQL, SQL_INVERSE),
    ]
