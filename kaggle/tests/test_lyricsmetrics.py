"""Contrôles des paroles sans GPU : français (non-régression), hébreu, mélange de langues, phrases imposées.
Lancer : cd kaggle && python3 -m unittest discover -s tests
Paroles de test génériques, écrites pour l'occasion (aucune donnée réelle)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import lyricsmetrics as lm  # noqa: E402

FR_STANDARD = """[Verse 1]
Maman tu es la lumière de mes matins
Ton sourire éclaire le chemin
Gamin je courais dans ton jardin
Tout est pour le bien, tu me tiens la main
On a dansé sous la pluie d'été
Ta voix douce pour me consoler
Les gâteaux du dimanche au goût sucré
Et ces chansons qu'on aimait chanter

[Chorus]
Joyeux anniversaire maman chérie
Merci pour la tendresse et pour la vie
Que la fête commence, allume les bougies
Tu es mon étoile, mon plus beau pays

[Verse 2]
Ta maison sent la cannelle et le thé
Les photos d'hier sur la cheminée
Mamie racontait l'histoire du passé
Le cœur léger, on va tout partager
Les années filent comme des oiseaux
Mais ton rire reste toujours aussi beau
On se retrouve autour du piano
Et le temps s'arrête, c'est un cadeau

[Chorus]
Joyeux anniversaire maman chérie
Merci pour la tendresse et pour la vie
Que la fête commence, allume les bougies
Tu es mon étoile, mon plus beau pays

[Bridge]
Le temps passe vite mais l'amour reste là
Je garderai ton rire au fond de moi
Chaque matin tu chantes tout bas
Mon chemin est plus doux grâce à toi

[Chorus]
Joyeux anniversaire maman chérie
Merci pour la tendresse et pour la vie
Que la fête commence, allume les bougies
Tu es mon étoile, mon plus beau pays

[Outro]
À la santé de ceux qu'on aime
Lève ton verre, c'est la vie même"""

FR_COUPLET = """[Couplet]
Dans le jardin de ton enfance
Les roses chantent ton prénom
On a gardé chaque silence
Comme un trésor dans la maison

[Refrain]
Joyeux anniversaire, toi qui fais briller nos jours
On lève nos verres, on t'offre tout notre amour

[Couplet]
Les vacances au bord de la mer
Tes éclats de rire au soleil
Tu nous apprends à tout refaire
Chaque matin est un réveil

[Refrain]
Joyeux anniversaire, toi qui fais briller nos jours
On lève nos verres, on t'offre tout notre amour"""

# Chanson courte en français avec « Gam zou lé-tova » (« tout est pour le bien ») dans le refrain.
FR_MIX = """[Verse 1]
Quand la pluie tombe sur nos fenêtres
Tu souris et tu dis tout bas
Que demain tout peut renaître
Que le soleil reviendra

[Chorus]
Gam zou lé-tova, tout est pour le bien
On avance ensemble, main dans la main
Gam zou lé-tova, demain sera doux
L'amour est plus fort que tout

[Verse 2]
Tu m'as appris à garder le sourire
Même quand le vent soufflait trop fort
Tu disais que le meilleur reste à venir
Et ta main me guidait vers le port

[Chorus]
Gam zou lé-tova, tout est pour le bien
On avance ensemble, main dans la main
Gam zou lé-tova, demain sera doux
L'amour est plus fort que tout"""

# Chanson courte en hébreu (sans nikoud), refrain « גם זו לטובה, אמא שלי ».
HE_SONG = """[Verse 1]
אני זוכרת את הבית הישן
עם הריח של לחם חם בבוקר
את הצחוק שלך בחדר הקטן
וכל השירים ששרנו יחד

[Chorus]
גם זו לטובה, אמא שלי
גם זו לטובה, את האור שלי
גם זו לטובה, בכל יום מחדש
גם זו לטובה, את הלב שלי

[Verse 2]
בכל בוקר את מחייכת אליי
ואומרת שהכל יהיה בסדר
גם בימים קשים את שרה איתי
והשמש חוזרת אל החדר

[Chorus]
גם זו לטובה, אמא שלי
גם זו לטובה, את האור שלי
גם זו לטובה, בכל יום מחדש
גם זו לטובה, את הלב שלי"""


class FrenchNonRegression(unittest.TestCase):
    """Valeurs relevées avec le code d'avant l'ajout de l'hébreu (commit 436b553) : elles ne doivent pas bouger."""

    def test_standard_song(self):
        m = lm.analyze(FR_STANDARD, "fr", ["Joyeux anniversaire maman"])
        self.assertEqual(m, {
            "sections": ["Verse 1", "Chorus", "Verse 2", "Chorus", "Bridge", "Chorus", "Outro"],
            "lines": 34, "words": 241, "syllables_mean": 9.3, "syllables_sd": 0.8, "lines_over_12": 0,
            "rhyme_rate": 0.68, "has_chorus": True, "chorus_consistent": True, "chorus_count": 3,
            "french_stopword_ratio": 0.44, "distinct_word_ratio": 0.51, "phrases_found": [True],
        "bracket_lines": 0, "stray_words": [], "english_lines": 0})
        self.assertEqual(lm.verdict(m, "standard", "fr"), {"pass": True, "problems": []})

    def test_short_song_missing_phrase(self):
        m = lm.analyze(FR_COUPLET, "fr", ["Tout est pour le bien"])
        self.assertEqual((m["lines"], m["words"], m["syllables_mean"], m["syllables_sd"], m["rhyme_rate"],
                          m["french_stopword_ratio"], m["distinct_word_ratio"], m["phrases_found"]),
                         (12, 82, 8.9, 1.6, 0.83, 0.49, 0.62, [False]))
        self.assertEqual(lm.verdict(m, "courte", "fr"),
                         {"pass": False, "problems": ["1 phrase(s) demandée(s) absente(s)"]})

    def test_syllables_and_rhymes(self):
        got = [(lm.line_syllables(l), lm.rhyme_key(l)) for _, ls in lm.sections(FR_COUPLET) for l in ls]
        self.assertEqual(got, [(8, "enk"), (7, "om"), (8, "enk"), (8, "on"), (12, "our"), (10, "our"),
                               (8, "e"), (8, "el"), (8, "e"), (8, "el"), (12, "our"), (10, "our")])

    def test_shouting_and_french_tags(self):
        self.assertEqual(lm.normalize_tags("[COUPLET 1]\nJE T'AIME MAMAN\n[REFRAIN]\nJOYEUX ANNIVERSAIRE"),
                         "[Verse 1]\nJe t'aime maman\n[Chorus]\nJoyeux anniversaire")

    def test_french_phrase_stays_strict(self):
        # Une phrase française n'est pas comparée « au squelette » : « lien » n'est pas « bien ».
        self.assertEqual(lm.phrases_found("[Chorus]\nTout est pour le lien", ["Tout est pour le bien"]), [False])
        self.assertEqual(lm.phrases_found("[Chorus]\nTout est pour le bien !", ["tout est pour le BIEN"]), [True])

    def test_not_french(self):
        m = lm.analyze(HE_SONG, "fr")
        self.assertIn("ne semble pas en français", lm.verdict(m, "courte", "fr")["problems"])


class Hebrew(unittest.TestCase):
    def test_hebrew_song_passes(self):
        m = lm.analyze(HE_SONG, "he", ["גם זו לטובה"])
        self.assertEqual(m["lines"], 16)
        self.assertEqual(m["words"], 85)
        self.assertEqual(m["hebrew_share"], 1.0)
        self.assertGreater(m["hebrew_stopword_ratio"], 0.3)
        self.assertTrue(6 <= m["syllables_mean"] <= 12)
        self.assertGreater(m["rhyme_rate"], 0)
        self.assertEqual(m["phrases_found"], [True])
        self.assertEqual(lm.verdict(m, "courte", "he"), {"pass": True, "problems": []})

    def test_niqqud_does_not_split_words(self):
        self.assertEqual(lm._words("גַּם זוּ לְטוֹבָה"), ["גם", "זו", "לטובה"])
        self.assertEqual(lm.line_syllables("גם זו לטובה"), lm.line_syllables("גַּם זוּ לְטוֹבָה"))

    def test_vers_longs_en_hebreu(self):
        # L'estimation compte ~1,7 syllabe de trop par vers hébreu : seuil 14 sur l'estimation (≈ 12 réelles).
        ok = "כל שנה מחדש את החיים רוקדת"      # 11 syllabes réelles, 13 estimées
        long_ = "אני אוהבת אותך אליוט כמו דינוזאור"  # 13 réelles, 15 estimées
        self.assertEqual((lm.line_syllables(ok, "he"), lm.line_syllables(long_, "he")), (13, 15))
        lyr = "[Verse]\n" + "\n".join([ok] * 8) + "\n[Chorus]\n" + "\n".join([ok] * 4)
        self.assertEqual(lm.analyze(lyr, "he")["lines_over_12"], 0)
        self.assertEqual(lm.analyze(lyr.replace(ok, long_), "he")["lines_over_12"], 12)
        self.assertEqual(lm.analyze("[Verse]\n" + "un deux trois quatre cinq six sept huit neuf dix onze douze treize", "fr")
                         ["lines_over_12"], 1)  # français : seuil inchangé

    def test_ecriture_inattendue(self):
        # Accidents vus sur Gemma 4 (2026-12-06) : arabe, coréen et thaï collés dans l'hébreu, fragment latin dans un mot.
        for bad in ("את מטפלת בה بكل אהבה", "רץ들이 אליך עם שמחה", "עם รถ של כבאי אדום", "בין סמingly של ירושלים",
                    "בין סמTOות של ירושלים"):
            lyr = HE_SONG.replace("[Chorus]", "[Chorus]\n" + bad, 1)
            m = lm.analyze(lyr, "he")
            self.assertTrue(m["stray_words"], bad)
            self.assertTrue(any(p.startswith("mots dans une écriture inattendue")
                                for p in lm.verdict(m, "standard", "he")["problems"]), bad)
        # Rien à signaler : hébreu seul, nom en lettres latines, français accentué, niqqud, ligatures.
        self.assertEqual(lm.analyze(HE_SONG, "he")["stray_words"], [])
        self.assertEqual(lm.analyze(HE_SONG.replace("[Chorus]", "[Chorus]\nעם Biscuit בדרך", 1), "he")["stray_words"], [])
        self.assertEqual(lm.analyze(FR_STANDARD + "\nŒuvre, cœur, déjà, Straße, señora", "fr")["stray_words"], [])
        self.assertEqual(lm.analyze("[Verse]\nגַּם זוּ לְטוֹבָה", "he")["stray_words"], [])
        # Signes sans écriture propre (revue du 2026-12-06) : indicateurs ordinaux, lettres modificatives, exposants.
        for ok in ("Feliz 80º aniversário", "A 1ª vez que te vi", "Le 1ᵉʳ janvier", "Inshaʾallah", "Lʼamour",
                   "Dix m² de jardin", "Henri Ⅱ et ½ gâteau", "My 2ⁿᵈ chance", "x au carré, 2ⁱ", "5 µg de sucre"):
            self.assertEqual(lm.stray_words([ok]), [], ok)
        # Une vraie écriture étrangère, même en lettre modificative, reste signalée ; suffixe hébreu collé aussi.
        self.assertEqual(lm.stray_words(["Привет", "selfieים", "аᵸ"]), ["привет", "selfieים", "аᵸ"])
        self.assertEqual([lm.letter_script(c) for c in "aשº²ж"], ["latin", "he", "neutral", "neutral", "other"])

    def test_hebrew_syllables(self):
        for word, n in (("שלום", 2), ("אמא", 2), ("לטובה", 3), ("גם", 1), ("אהבה", 3), ("ירושלים", 4)):
            self.assertEqual(lm.he_syllables(word), n, word)

    def test_hebrew_rhyme(self):
        self.assertEqual(lm.rhyme_key("אמא שלי"), lm.rhyme_key("האור שלי"))
        self.assertEqual(lm.rhyme_key("שלום"), lm.rhyme_key("חלום"))

    def test_french_lyrics_are_not_hebrew(self):
        m = lm.analyze(FR_MIX, "he")
        self.assertIn("ne semble pas en hébreu", lm.verdict(m, "courte", "he")["problems"])

    def test_hebrew_tags_and_no_case(self):
        self.assertEqual(lm.normalize_tags("[פזמון]\nגם זו לטובה\n[בית 2]\nשלום"),
                         "[Chorus]\nגם זו לטובה\n[Verse 2]\nשלום")
        # Pas de casse en hébreu : une ligne latine en majuscules au milieu n'est pas un texte « crié ».
        self.assertIn("MAZAL TOV", lm.normalize_tags("[Chorus]\nMAZAL TOV\nגם זו לטובה אמא שלי"))

    def test_other_latin_letters(self):
        self.assertEqual(lm._words("Mi corazón, così, coração"), ["mi", "corazón", "così", "coração"])
        self.assertEqual(lm.line_syllables("Mi corazón y tu canción", "es"), 8)


class Mix(unittest.TestCase):
    def test_french_with_hebrew_expression_passes(self):
        m = lm.analyze(FR_MIX, "fr", [], mix="he")
        self.assertEqual(m["mix_expressions"], ["Gam zou lé-tova"])
        self.assertEqual(m["mix_count"], 1)
        self.assertLess(m["mix_word_share"], 0.3)
        self.assertGreater(m["french_stopword_ratio"], 0.12)
        self.assertEqual(lm.verdict(m, "courte", "fr"), {"pass": True, "problems": []})

    def test_mix_without_expression_is_rejected(self):
        m = lm.analyze(FR_MIX.replace("Gam zou lé-tova", "Oh maman"), "fr", [], mix="he")
        self.assertIn("aucune expression en hébreu", lm.verdict(m, "courte", "fr")["problems"])

    def test_too_many_foreign_words(self):
        heavy = "\n".join(l if l.startswith("[") else "Mazal tov, Toda raba, Lé'haïm " + l for l in FR_MIX.split("\n"))
        m = lm.analyze(heavy, "fr", [], mix="he")
        self.assertIn("trop de mots en hébreu", lm.verdict(m, "courte", "fr")["problems"])

    def test_hebrew_letters_in_french_song(self):
        m = lm.analyze(FR_MIX.replace("Gam zou lé-tova", "גם זו לטובה"), "fr", ["גם זו לטובה"], mix="he")
        self.assertGreater(m["non_latin_share"], 0)
        self.assertEqual(m["phrases_found"], [True])
        self.assertIn("expression à écrire en lettres latines", lm.verdict(m, "courte", "fr")["problems"])

    def test_declared_free_expression(self):
        lyr = FR_MIX.replace("Gam zou lé-tova", "Forever and ever")
        self.assertEqual(lm.analyze(lyr, "fr", [], mix="en")["mix_count"], 1)  # idée connue en anglais
        lyr = FR_MIX.replace("Gam zou lé-tova", "Sweet mama")
        self.assertEqual(lm.analyze(lyr, "fr", [], mix="en")["mix_count"], 0)
        self.assertEqual(lm.analyze(lyr, "fr", [], mix="en", declared=["Sweet mama"])["mix_count"], 1)


class WrongLanguageLines(unittest.TestCase):
    # Vu le 2026-12-06 (Ministral sur CPU, « Hanouka avec quelques mots d'hébreu ») : couplets en anglais entre
    # crochets, refrain en français ; les contrôles passaient. Strophes de test écrites pour l'occasion.
    EN_STANZA = ("[Around the candles of the night,\nWe sing together, you and I,\n"
                 "Every flame is shining bright,\nLike the stars up in the sky.]")

    def test_couplets_en_anglais_refuses(self):
        lyr = FR_MIX.replace("[Verse 1]", "[Verse 1]\n" + self.EN_STANZA.strip("[]"), 1)
        m = lm.analyze(lyr, "fr", [], mix="he")
        self.assertEqual(m["english_lines"], 4)
        self.assertIn("4 vers en anglais", lm.verdict(m, "courte", "fr")["problems"])

    def test_strophe_entre_crochets_refusee(self):
        lyr = FR_MIX.replace("[Verse 1]", "[Verse 1]\n" + self.EN_STANZA, 1)
        m = lm.analyze(lyr, "fr", [], mix="he")
        self.assertEqual(m["bracket_lines"], 2)  # premier et dernier vers de la strophe
        self.assertIn("crochets dans les vers", lm.verdict(m, "courte", "fr")["problems"])

    def test_francais_et_quelques_mots_anglais_acceptes(self):
        for lyr, mix in ((FR_STANDARD, ""), (FR_MIX, "he"), (FR_MIX.replace("Gam zou lé-tova", "Forever and ever"), "en")):
            m = lm.analyze(lyr, "fr", [], mix=mix)
            self.assertEqual((m.get("english_lines", 0), m["bracket_lines"]), (0, 0), mix)
        # Un seul vers en anglais (un refrain emprunté, « Happy birthday to you ») reste toléré.
        lyr = FR_STANDARD.replace("Joyeux anniversaire maman chérie", "Happy birthday to you and the family", 1)
        m = lm.analyze(lyr, "fr", [])
        self.assertEqual(m["english_lines"], 1)
        self.assertNotIn("vers en anglais", " ".join(lm.verdict(m, "standard", "fr")["problems"]))
        self.assertFalse(lm._english_line("Tu as le sourire, on danse à la fête"))  # « as », « on », « a » : français

    def test_mix_anglais_et_autres_langues_non_comptes(self):
        self.assertNotIn("english_lines", lm.analyze(self.EN_STANZA.strip("[]"), "fr", [], mix="en"))
        self.assertNotIn("english_lines", lm.analyze("[Verse]\nIch will was in dir ist", "de", []))


class Phrases(unittest.TestCase):
    def test_hebrew_phrase_found_in_transliteration(self):
        self.assertEqual(lm.phrases_found(FR_MIX, ["גם זו לטובה"]), [True])
        self.assertEqual(lm.phrases_found(FR_MIX, ["גַּם זוּ לְטוֹבָה"]), [True])

    def test_transliteration_variants(self):
        for variant in ("Gam zu letova", "Gamzou letovah", "GAM ZOU LE TOVA", "Gam zou lé-tova"):
            self.assertEqual(lm.phrases_found(FR_MIX, [variant]), [True], variant)

    def test_latin_phrase_found_in_hebrew_song(self):
        self.assertEqual(lm.phrases_found(HE_SONG, ["Gam zou lé-tova", "Ima chéli"], "he"), [True, True])

    def test_absent_and_unverifiable(self):
        # Idée connue absente : False ; phrase hébraïque inconnue dans une chanson française : None (non vérifiable),
        # qui ne compte pas comme absente (sinon trois réécritures inutiles).
        found = lm.phrases_found(FR_MIX, ["Mazal tov", "שלום לך אמא יקרה"])
        self.assertEqual(found, [False, None])
        m = lm.analyze(FR_MIX, "fr", ["שלום לך אמא יקרה"], mix="he")
        self.assertEqual(lm.verdict(m, "courte", "fr"), {"pass": True, "problems": []})
        # Une phrase en lettres latines dans une chanson en hébreu reste telle quelle : vérifiable.
        self.assertEqual(lm.phrases_found(HE_SONG, ["Je t'aime maman"], "he"), [False])

    def test_no_false_positive_in_french(self):
        from pipeline import langs
        lines = (FR_STANDARD + "\n" + FR_COUPLET).split("\n")
        for items in (langs.IDEAS["he"], langs.IDEAS["yi"], langs.IDEAS["ar"]):
            for it in items:
                for f in langs.forms(it):
                    self.assertEqual(lm.phrases_found(FR_STANDARD + "\n" + FR_COUPLET, [f]), [False], f)
                    self.assertFalse(any(langs.expressions_in(l, "fr", it["lang"]) for l in lines), f)


if __name__ == "__main__":
    unittest.main()
