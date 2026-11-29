// Preset steps of the case flow. Each one sends a user message to the agent.
export const TASKS = [
  {
    key: "phenotype",
    label: "1 · Phänotyp erfassen",
    prompt:
      "Lies die klinischen Angaben dieses Falls und schlage passende HPO-Terme vor (mit Zitat aus dem Text). " +
      "Erfasse auch ausdrücklich verneinte Befunde als 'excluded'. Lass mich die Terme anschließend mit " +
      "confirm_hpo_terms bestätigen.",
  },
  {
    key: "analyse",
    label: "2 · Varianten analysieren",
    prompt:
      "Analysiere den Fall: annotiere die Varianten, filtere sie, priorisiere Gene anhand der bestätigten " +
      "HPO-Terme und prüfe die besten Kandidaten mit gnomAD, ClinVar, Gen-Krankheits-Profilen und Literatur. " +
      "Speichere am Ende eine Rangliste mit ACMG-Evidenz und fasse das Ergebnis kurz zusammen.",
  },
  {
    key: "report",
    label: "3 · Befund entwerfen",
    prompt:
      "Erstelle den Entwurf des Befundberichts auf Deutsch aus den bestätigten HPO-Termen und den gespeicherten " +
      "Kandidaten. Berücksichtige meine Bewertungen der Kandidaten (akzeptiert/abgelehnt).",
  },
] as const;
