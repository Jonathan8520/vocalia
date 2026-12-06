"""Couche de prononciation (pipeline/pronounce.py) sans GPU : graphie chantée envoyée à ACE-Step, jamais affichée.
Lancer : cd kaggle && python3 -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import pronounce  # noqa: E402
from pipeline.pronounce import (DEFAULT_FIN, DEFAULT_HET, FINS, HET_HEBREW, changed_lines, clean_fin,  # noqa: E402
                                clean_het, hebrew_context, load_lexicon, looks_hebrew, render, to_singing)

SONG = """[Verse]
Ce soir c'est 'Hanouka, on allume les bougies
On lève nos verres et on dit lé'haïm

[Chorus]
'Hag saméa'h, 'hag saméa'h, la lumière danse
De Pourim à Pessa'h, Siman tov, kol hakavod"""

# Paroles 100 % françaises, pleines de pièges : rien ne doit bouger, même dans une chanson mélangée avec l'hébreu.
FRENCH_TRAPS = [
    "L'homme d'habitude rentre aujourd'hui",
    "Le prud'homme de Roc'h a dit qu'hier il pleuvait",
    "J'ai vu l'hiver d'hier et l'heure qu'il est",
    "Le khôl de ses yeux, la khâgne et le Khan",
    "Le cheikh, le kolkhoze et les Khmers",
    "Elle a dit 'Homme de peu' en riant",
    "Il chantait 'Happy birthday' à tue-tête",
    "Les Maccabées, Akhenaton et Judas",
    "Saba et Sarah sont dans le hall",
    "Le Kh rouge et le 'H muet",
    "Michka joue avec Chloé dans le jardin",
    "C'est l'heure du goûter, mon cœur, mon trésor",
    "Il a acheté du pain, du vin et du thym",
    "Un garçon, une chanson, un pardon",
    # noms propres avec « kh » (hors lexique, capitalisés) et « ckh » : jamais touchés
    "Mazal tov Mikhaël, Mikhaïl et Mikhail",
    "Khéops, Khéphren, Tchekhov et Toutankhamon",
    "Khadija et Akhmatova à Stockholm avec Beckham",
    # mots français proches d'un mot du lexique écrit autrement (clé souple)
    "Il cala la porte et pesa le pour et le contre",
    "Une barkhane dans le désert, un blockhaus, des sikhs",
]


class TestFrenchUntouched(unittest.TestCase):
    def test_french_false_positives(self):
        for mix in ("", "he"):
            for het in ("r", "kh", "'h", "ch", HET_HEBREW):
                for fin in FINS:
                    for line in FRENCH_TRAPS:
                        self.assertEqual(to_singing(line, "fr", mix, het=het, fin=fin), line,
                                         (line, mix, het, fin))

    def test_no_hebrew_no_change(self):
        song = "[Verse]\n" + "\n".join(FRENCH_TRAPS) + "\n\n[Chorus]\nJoyeux anniversaire maman\n"
        self.assertEqual(to_singing(song, "fr", ""), song)
        self.assertEqual(to_singing(song, "fr", "he"), song)
        self.assertEqual(changed_lines(song, to_singing(song, "fr", "he")), 0)

    def test_elisions_kept(self):
        self.assertEqual(to_singing("Pour l'homme et d'Hanouka", "fr", "he"), "Pour l'homme et d'Khanouka")
        self.assertEqual(to_singing("Pour l'homme et d'Hanouka", "fr", "he", het="'h"), "Pour l'homme et d'Hanouka")

    def test_other_languages_untouched(self):
        for lang in ("en", "he", "es", "yi", "ar"):
            self.assertEqual(to_singing(SONG, lang, "he"), SONG, lang)


class TestHebrewWords(unittest.TestCase):
    def test_het_spellings(self):
        line = "Joyeux 'Hanouka maman"
        self.assertEqual(to_singing(line, "fr", "he", het="r"), "Joyeux Ranouka maman")
        self.assertEqual(to_singing(line, "fr", "he", het="kh"), "Joyeux Khanouka maman")
        self.assertEqual(to_singing(line, "fr", "he", het="'h"), line)
        self.assertEqual(to_singing(line, "fr", "he", het="ch"), "Joyeux Chanouka maman")
        self.assertEqual(to_singing(line, "fr", "he", het=HET_HEBREW), "Joyeux חנוכה maman")
        self.assertEqual(to_singing(line, "fr", "he"), to_singing(line, "fr", "he", het=DEFAULT_HET))

    def test_medial_and_final_het(self):
        self.assertEqual(to_singing("On dit lé'haïm", "fr", "he", het="r"), "On dit léraïme")
        self.assertEqual(to_singing("On dit lé'haïm", "fr", "he", het="kh"), "On dit lékhaïme")
        self.assertEqual(to_singing("Baroukh haba mon fils", "fr", "he"), "Baroukh haba mon fils")
        self.assertEqual(to_singing("De Pourim à Pessa'h", "fr", "he"), "De Pourime à Pessakh")
        self.assertEqual(to_singing("'Hag saméa'h", "fr", "he", het="kh"), "Khag saméakh")

    def test_common_spellings(self):
        # Graphies courantes d'un mot du lexique (variantes, ou clé souple) : le ח est chanté.
        for w in ("Hanoukah", "Hanoukkah", "Hannouka", "Hanoucka", "Hanuka", "Chanoukka", "Khanouka", "Hanoukka"):
            self.assertEqual(to_singing(f"Joyeux {w} à tous", "fr", "he"), "Joyeux Khanouka à tous", w)
        self.assertEqual(to_singing("La Hanoukiah brille", "fr", "he"), "La Khanoukia brille")
        self.assertEqual(to_singing("Joyeux Pesah", "fr", "he"), "Joyeux Pessakh")
        self.assertEqual(to_singing("Simhat Torah", "fr", "he"), "Simmkhat Tora")
        self.assertEqual(to_singing("Barouh haba", "fr", "he"), "Baroukh haba")
        self.assertEqual(to_singing("La Megila de Pourim", "fr", "he"), "La Méguila de Pourime")
        self.assertEqual(to_singing("Refuah shlemah, maman", "fr", "he"), "Réfoua chéléma, maman")
        self.assertEqual(to_singing("Un peu de simha", "fr", ""), "Un peu de simmkha")
        # saméa'h seul, après une fête écrite à la française ou à l'anglaise
        self.assertEqual(to_singing("Hanouka sameah", "fr", "he"), "Khanouka saméakh")
        self.assertEqual(to_singing("Pessah sameah", "fr", "he"), "Pessakh saméakh")
        self.assertEqual(to_singing("Chabbat sameah", "fr", "he"), "Chabbat saméakh")
        self.assertEqual(to_singing("Chanukah sameach", "fr", "he"), "Khanouka saméakh")
        self.assertEqual(to_singing("Hanouka sameah", "fr", "", het="kh"), "Khanouka saméakh")

    def test_plurals_sung_as_written(self):
        self.assertEqual(to_singing("Les soufganiyot et le sévivon des enfants", "fr", "he"),
                         "Les soufganiyot et le sévivone des enfants")
        self.assertEqual(to_singing("Les matsot de Pessah", "fr", "he"), "Les matsot de Pessakh")
        self.assertEqual(to_singing("Les matsot", "fr", "he", fin="toutes"), "Les matsote")
        self.assertEqual(to_singing("Une soufganiya", "fr", "he"), "Une soufganiya")

    def test_mute_e_out_of_lexicon(self):
        # Mots hébreux hors lexique (« 'h » interne) : le e muet français devient é.
        for display, sung in (("Me'hila", "Mékhila"), ("Ne'hama", "Nékhama"), ("Re'hovot", "Rékhovot"),
                              ("Ye'hiel", "Yékhiel"), ("Le'hem", "Lékhème")):
            self.assertEqual(to_singing(f"Un {display} ici", "fr", "he"), f"Un {sung} ici", display)

    def test_french_reading_traps(self):
        # ch = ש, fins nasales et consonnes finales (fin standard), u -> ou, e -> é, s -> ss, ts.
        self.assertEqual(to_singing("Chabbat chalom à tous", "fr", "he"), "Chabbat chalomme à tous")
        self.assertEqual(to_singing("Le shabbat de Sarah", "fr", "he"), "Le chabbat de Sarah")
        self.assertEqual(to_singing("Sévivon tourne", "fr", "he"), "Sévivone tourne")
        self.assertEqual(to_singing("Gam zou lé-tova", "fr", "he"), "Gamme zou lé-tova")
        self.assertEqual(to_singing("La tsedaka", "fr", "he"), "La tsédaka")
        self.assertEqual(to_singing("Mazal tov, mazal tov", "fr", "he"), "Mazal tov, mazal tov")

    def test_fins(self):
        self.assertEqual(to_singing("Chabbat chalom", "fr", "he", fin="aucune"), "Chabbat chalom")
        self.assertEqual(to_singing("Chabbat chalom", "fr", "he", fin="standard"), "Chabbat chalomme")
        self.assertEqual(to_singing("Chabbat chalom", "fr", "he", fin="toutes"), "Chabbate chalomme")
        self.assertEqual(to_singing("Siman tov", "fr", "he", fin="aucune"), "Siman tov")
        self.assertEqual(to_singing("Siman tov", "fr", "he"), "Simane tov")
        # « aucune » ne touche que les fins : le ח reste converti
        self.assertEqual(to_singing("On dit lé'haïm", "fr", "he", fin="aucune"), "On dit lékhaïm")

    def test_variants_and_hebrew_script_input(self):
        self.assertEqual(to_singing("L'chaim les amis", "fr", "he"), "Lékhaïme les amis")
        self.assertEqual(to_singing("Joyeux חנוכה maman", "fr", ""), "Joyeux Khanouka maman")
        self.assertEqual(to_singing("Joyeux Khanouka maman", "fr", "", het="'h"), "Joyeux 'Hanouka maman")
        self.assertEqual(to_singing("'Hag saméa'h, lé'haïm", "fr", "he", het=HET_HEBREW), "חג שמח, לחיים")

    def test_case_kept(self):
        self.assertEqual(to_singing("'hanouka et 'Hanouka", "fr", "he"), "khanouka et Khanouka")

    def test_glottal_and_hyphens(self):
        self.assertEqual(to_singing("Ma'oz Tsour, chantons", "fr", "he"), "Ma-oz Tsour, chantons")
        self.assertEqual(to_singing("Lé-chana ha-ba'a bi-Yérouchalaïm", "fr", "he"),
                         "Lé-chana ha-ba-a bi-Yérouchalaïme")
        self.assertEqual(to_singing("Lé chana ha ba'a bi Yérouchalaïm", "fr", "he"),
                         "Lé chana ha ba-a bi Yérouchalaïme")

    def test_lexicon_word_triggers_without_mix(self):
        # Un mot du lexique suffit (la mère a écrit « 'Hanouka » sans cocher le mélange).
        self.assertEqual(to_singing("Joyeux 'Hanouka maman", "fr", ""), "Joyeux Khanouka maman")
        self.assertEqual(to_singing("La sim'ha dans nos cœurs", "fr", ""), "La simmkha dans nos cœurs")

    def test_generic_rules_need_context(self):
        # Hors lexique : « 'H » initial ou « kh » seulement s'il y a de l'hébreu dans la chanson.
        line = "Un 'hotam doré et des brakhot"
        self.assertEqual(to_singing(line, "fr", ""), line)
        self.assertEqual(to_singing(line, "fr", "he"), "Un khotamme doré et des brakhot")
        self.assertEqual(to_singing(line + "\nJoyeux 'Hanouka", "fr", ""),
                         "Un khotamme doré et des brakhot\nJoyeux Khanouka")
        # mot du lexique (« 'Hala », la brioche du chabbat) : converti même sans mélange
        self.assertEqual(to_singing("Une 'hala dorée", "fr", ""), "Une khala dorée")
        # « 'h » à l'intérieur d'un mot (après deux lettres) : toujours de l'hébreu
        self.assertEqual(to_singing("Un ma'hzor ancien", "fr", ""), "Un makhzor ancien")

    def test_imposed_phrases(self):
        # Les phrases imposées passent par la même couche et donnent le contexte hébreu.
        self.assertEqual(to_singing("Ce soir, lé'haïm !", "fr", "", phrases=["lé'haïm"]), "Ce soir, lékhaïme !")
        self.assertEqual(to_singing("Un 'hotam doré", "fr", "", phrases=["'Hag saméa'h"]), "Un khotamme doré")
        self.assertEqual(to_singing("Un 'hotam doré", "fr", "", phrases=["חג שמח"]), "Un khotamme doré")
        self.assertEqual(to_singing("Un 'hotam doré", "fr", "", phrases=["Bon anniversaire"]), "Un 'hotam doré")
        self.assertTrue(hebrew_context("Bonne fête", "", ["חג שמח"]))
        self.assertFalse(hebrew_context("Bonne fête", "", ["Bonne fête maman"]))
        self.assertTrue(hebrew_context("Bonne fête", "he"))
        self.assertTrue(hebrew_context("Joyeux 'Hanouka"))

    def test_structure_kept(self):
        sung = to_singing(SONG, "fr", "he")
        self.assertNotEqual(sung, SONG)
        self.assertEqual(len(sung.split("\n")), len(SONG.split("\n")))
        for a, b in zip(SONG.split("\n"), sung.split("\n")):
            if a.startswith("[") or not a.strip():
                self.assertEqual(a, b)
            else:
                self.assertEqual(len(a.split()), len(b.split()), (a, b))
        self.assertEqual(changed_lines(SONG, sung), 4)
        crlf = "[Verse]\r\nJoyeux 'Hanouka\r\n"
        self.assertEqual(to_singing(crlf, "fr", "he"), "[Verse]\r\nJoyeux Khanouka\r\n")
        self.assertEqual(to_singing("", "fr", "he"), "")

    def test_soft_key(self):
        from pipeline.pronounce import soft_key
        self.assertEqual(soft_key("Hannouka"), soft_key("'Hanouka"))
        self.assertEqual(soft_key("Chanoukka"), soft_key("'Hanouka"))
        self.assertEqual(soft_key("Pesah"), soft_key("Pessa'h"))
        self.assertNotEqual(soft_key("pesa"), soft_key("Pessa'h"))  # le h final (ח) est gardé
        self.assertEqual(soft_key("ab"), "")
        # Aucun mot de la liste française ne tombe sur un mot du lexique par la clé souple.
        lex = load_lexicon()
        for line in FRENCH_TRAPS:
            for w in line.replace(",", " ").replace("'", " ").split():
                self.assertFalse(lex.find([w]) and not lex.forms.get(pronounce._key(w)), w)

    def test_looks_hebrew(self):
        self.assertTrue(looks_hebrew("sim'ha", "", False))
        self.assertTrue(looks_hebrew("'Hala", "Une 'Hala", True))
        self.assertFalse(looks_hebrew("'Hala", "Une 'Hala", False))
        self.assertFalse(looks_hebrew("'Homme'", "Il a dit 'Homme'", True))
        for w in ("l'homme", "d'habitude", "aujourd'hui", "prud'homme", "Roc'h", "khâgne", "cheikh", "Kh", "'H",
                  "Mikhaël", "Tchekhov", "Khéops", "Stockholm", "stockholm", "beckham"):
            self.assertFalse(looks_hebrew(w, w, True), w)
        self.assertTrue(looks_hebrew("brakhot", "des brakhot", True))


class TestParameters(unittest.TestCase):
    def test_clean_het(self):
        for ok in ("r", "kh", "'h", "ch", "ח", "'kh", "x"):
            self.assertEqual(clean_het(ok), ok)
        self.assertEqual(clean_het("KH"), "kh")
        self.assertEqual(clean_het(" kh "), "kh")
        for bad in ("", None, 5, "bad!!", "x y", "rrrr", "<b>", "{H}"):
            self.assertEqual(clean_het(bad), DEFAULT_HET, bad)

    def test_same_rule_as_worker(self):
        """pronHet du Worker (PRON_HET -> params.pron.het) accepte exactement ce que clean_het garde (si Node est là)."""
        import json
        import shutil
        import subprocess
        node = shutil.which("node")
        engine = os.path.join(os.path.dirname(__file__), "..", "..", "worker", "src", "engine.js")
        if not node or not os.path.exists(engine):
            self.skipTest("Node ou le Worker absent")
        values = ["r", "kh", "'h", "ch", "ח", "x", "R", " KH ", "’h", "'kh", "he", "", "khhhh", "<b>", "k h", "1", "{H}",
                  "ḥ", "é", "חח", "h'", "x'h", "rrrr", "bad!!"]
        script = ("import {pronHet} from " + json.dumps(os.path.abspath(engine)) + ";"
                  "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{"
                  "console.log(JSON.stringify(JSON.parse(s).map(pronHet)))});")
        r = subprocess.run([node, "--input-type=module", "-e", script], input=json.dumps(values), text=True,
                           capture_output=True, timeout=60)
        if r.returncode:
            self.skipTest("import du Worker impossible : " + r.stderr[:200])
        for v, w in zip(values, json.loads(r.stdout)):
            if w:  # envoyé par le Worker : le pipeline le garde tel quel (« he » : alphabet hébreu)
                self.assertEqual(clean_het(w), HET_HEBREW if w == "he" else w, (v, w))
            else:  # refusé par le Worker : le pipeline l'aurait refusé aussi
                self.assertEqual(clean_het(v), DEFAULT_HET, v)

    def test_clean_fin(self):
        self.assertEqual(clean_fin("toutes"), "toutes")
        self.assertEqual(clean_fin("aucune"), "aucune")
        for bad in ("", None, "x", 3):
            self.assertEqual(clean_fin(bad), DEFAULT_FIN)

    def test_render(self):
        self.assertEqual(render("{H}anouka", "kh"), "Khanouka")
        self.assertEqual(render("{H}anouka", "'h"), "'Hanouka")
        self.assertEqual(render("lé{h}aïm", "r"), "léraïm")

    def test_defaults(self):
        self.assertIn(DEFAULT_HET, ("'h", "kh", "r", "ch", HET_HEBREW))
        self.assertIn(DEFAULT_FIN, FINS)


class TestLexicon(unittest.TestCase):
    def setUp(self):
        self.lex = load_lexicon()

    def test_entries_well_formed(self):
        import json
        with open(pronounce.LEXICON_PATH, encoding="utf-8") as f:
            data = json.load(f)
        themes = set(data["themes"]) | set(pronounce.GENERIC)
        self.assertEqual(set(pronounce.HOLIDAYS) | set(pronounce.EVENTS), set(data["themes"]))
        seen = set()
        for e in data["entrees"]:
            self.assertTrue(e["affichage"] and e["he"] and e["sens"], e)
            self.assertNotIn(e["affichage"], seen)
            seen.add(e["affichage"])
            self.assertTrue(set(e["themes"]) <= themes, e["affichage"])
        for e in self.lex.entries:
            # la graphie chantée a autant de mots que l'affichage (même découpage pour les paroles synchronisées),
            # y compris quand l'expression est écrite sans ses traits d'union
            n, ns = len(e["affichage"].split(" ")), len(e["affichage"].replace("-", " ").split())
            for fin in FINS:
                tpl = render(self.lex.chant(e, fin), "kh")
                self.assertEqual(len(tpl.split(" ")), n, (e["affichage"], fin))
                self.assertEqual(len(pronounce.split_like(tpl, e["affichage"]).split()), ns, (e["affichage"], fin))
        self.assertGreaterEqual(len(seen), 100)
        # pluriels (Soufganiyot, Matsot) : même découpage, jamais une idée de plus
        self.assertTrue(self.lex.plurals)
        for e in self.lex.plurals:
            for fin in FINS:
                self.assertEqual(len(render(self.lex.chant(e, fin), "kh").split(" ")), len(e["affichage"].split(" ")))
            self.assertIs(e["idee"], False)

    def test_holidays_have_meaning(self):
        for holiday in pronounce.HOLIDAYS:
            entries = [e for e in self.lex.entries if holiday in e["themes"]]
            self.assertTrue(entries, holiday)
            self.assertTrue(all(len(e["sens"]) > 3 for e in entries), holiday)

    def test_ideas_follow_theme(self):
        han = [e["affichage"] for e in self.lex.ideas("Une chanson pour Hanouka avec les petits-enfants")]
        self.assertIn("'Hanouka", han)
        self.assertNotIn("Gam zou lé-tova", han[:3])
        pes = [e["affichage"] for e in self.lex.ideas("Le seder de Pessah en famille")]
        self.assertIn("Pessa'h", pes)
        self.assertNotIn("'Hanouka", pes)
        birthday = [e["affichage"] for e in self.lex.ideas("Anniversaire de ma sœur, 60 ans")]
        self.assertNotIn("'Hanouka", birthday)
        self.assertNotIn("Pessa'h", birthday)

    def test_ideas_without_theme_are_everyday_words(self):
        for d in ("Pour mes collègues de travail", "Une chanson joyeuse", "Pour ma sœur", ""):
            got = self.lex.ideas(d, n=40)
            self.assertTrue(got, d)
            for e in got:
                self.assertTrue(set(e["themes"]) & set(pronounce.NEUTRAL), (d, e["affichage"], e["themes"]))
                self.assertNotEqual(e["affichage"], "Saméa'h")  # adjectif : reconnu, jamais proposé

    def test_themes_common_wordings(self):
        for d, theme in (("Pour la mariée, Sarah", "mariage"), ("Ma fille se marie en juin", "mariage"),
                         ("Ma petite-fille Léa vient de naître", "naissance"), ("Pour Chanoukka", "hanouka"),
                         ("Joyeux Hanoukah", "hanouka")):
            self.assertEqual(self.lex.detect_themes(d), [theme], d)
        self.assertEqual(self.lex.detect_themes("Pour les 60 ans de Marie"), [])
        wedding = [e["affichage"] for e in self.lex.ideas("Pour la mariée, ma fille Léa")]
        self.assertIn("Mazal tov", wedding)
        self.assertIn("'Houppa", wedding)
        tou = [e["affichage"] for e in self.lex.ideas("Tou Bichvat")]
        self.assertIn("'Hag ha-Ilanot", tou)

    def test_meanings_fixed(self):
        sens = {e["affichage"]: e["sens"] for e in self.lex.entries}
        self.assertIn("fin novembre ou décembre", sens["'Hanouka"])
        self.assertIn("scellé", sens["Gmar 'hatima tova"])
        self.assertTrue(sens["Ma'oz Tsour"].startswith("« Forteresse, rocher"))

    def test_ideas_not_always_same_first(self):
        firsts = {self.lex.ideas(d)[0]["affichage"] for d in (
            "Une chanson douce pour maman", "Pour mon frère qui part en voyage", "Une chanson de réconfort",
            "Souvenirs d'enfance à la plage", "Pour la fête des mères", "Chanson joyeuse pour toute la famille")}
        self.assertGreater(len(firsts), 1)
        self.assertEqual(self.lex.ideas("Pour maman", salt="a"), self.lex.ideas("Pour maman", salt="a"))


if __name__ == "__main__":
    unittest.main()
