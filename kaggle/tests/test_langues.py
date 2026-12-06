"""Langues sans GPU : normalisation (niqqud), prompts du parolier, descriptions ACE-Step, contrôles Whisper simulés.
Lancer : cd kaggle && python3 -m unittest discover -s tests"""
import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import langs, lyrics, styles, textnorm  # noqa: E402

try:
    import numpy  # noqa: F401
    from pipeline import audio_qa
except ImportError:  # numpy absent : les tests de audio_qa sont sautés
    audio_qa = None

FR_MIX = """[Verse 1]
Quand la pluie tombe sur nos fenêtres
Tu souris et tu dis tout bas

[Chorus]
Gam zou lé-tova, tout est pour le bien
On avance ensemble, main dans la main
Gam zou lé-tova, demain sera doux
L'amour est plus fort que tout"""


class TextNorm(unittest.TestCase):
    def test_niqqud(self):
        self.assertEqual(textnorm.normalize_words("גַּם זוּ לְטוֹבָה, בְּכׇל־יוֹם!"), ["גם", "זו", "לטובה", "בכל", "יום"])
        self.assertEqual(textnorm.strip_niqqud("גַּם זוּ לְטוֹבָה בְּכׇל־יוֹם"), "גם זו לטובה בכל-יום")
        self.assertEqual(textnorm.strip_niqqud("Café crème"), "Café crème")
        self.assertEqual(textnorm.normalize_words("ג'ירפה צ׳יפס"), ["גירפה", "ציפס"])

    def test_french_words_unchanged(self):
        self.assertEqual(textnorm.normalize_words("L'amour, peut-être ? Cœur 2024 et 123456"),
                         ["l", "amour", "peut", "être", "coeur", "2024", "et"])

    def test_compare_hebrew(self):
        r = textnorm.compare("[Chorus]\nגַּם זוּ לְטוֹבָה", "גם זו לטובה", phonetic=True)
        self.assertEqual((r["recall"], r["recall_phonetic"]), (1.0, 1.0))
        # Orthographe pleine contre défective (אימא / אמא), lettre finale : le squelette tolère.
        r = textnorm.compare("אמא שלי, גם זו לטובה", "אימא שלי גם זה לטובה", phonetic=True)
        self.assertLess(r["recall"], 1.0)
        self.assertEqual(r["recall_phonetic"], 1.0)

    def test_compare_excludes_foreign_expression(self):
        transcript = "gamme sous les tôles tout est pour le bien on avance ensemble main dans la main"
        plain = textnorm.compare("[Chorus]\nGam zou lé-tova, tout est pour le bien\nOn avance ensemble, main dans la main",
                                 transcript)
        mixed = textnorm.compare("[Chorus]\nGam zou lé-tova, tout est pour le bien\nOn avance ensemble, main dans la main",
                                 transcript, exclude=["Gam zou lé-tova"])
        self.assertEqual(mixed["recall"], 1.0)
        self.assertEqual(mixed["excluded_words"], 4)
        self.assertLess(plain["recall"], 1.0)

    def test_compare_french_reference(self):
        # Valeur relevée avec le code d'avant l'ajout de l'hébreu.
        ref = "[Chorus]\nJoyeux anniversaire maman chérie\nMerci pour la tendresse et pour la vie"
        self.assertEqual(textnorm.compare(ref, "joyeux anniversaire maman cherie merci pour la vie"),
                         {"wer": 0.333, "recall": 0.667, "ref_words": 12, "hyp_words": 8})


class Langs(unittest.TestCase):
    def test_contract(self):
        self.assertEqual(langs.LANGUAGES, ("fr", "en", "es", "it", "de", "pt", "he"))
        self.assertEqual(langs.MIX_LANGUAGES, ("he", "en", "es", "it", "ar", "yi"))
        self.assertEqual(langs.mix_of({"language": "he", "mix": "he"}), "")
        self.assertEqual(langs.mix_of({"language": "fr", "mix": "xx"}), "")
        self.assertEqual(langs.mix_of({"language": "fr", "mix": "he"}), "he")
        self.assertEqual(langs.language_of({"language": "klingon"}), "fr")

    def test_whisper_names(self):
        self.assertEqual(langs.whisper_language("he"), "hebrew")
        self.assertEqual(langs.whisper_language("french"), "french")
        self.assertIsNone(langs.whisper_language(None))
        self.assertEqual(langs.code_of_whisper("<|yi|>"), "yi")
        self.assertEqual(langs.code_of_whisper("hebrew"), "he")

    def test_find_idea_any_script(self):
        for p in ("גם זו לטובה", "Gamzou letovah", "Gam zu letova !", "gam zou lé-tova"):
            self.assertEqual(langs.find_idea(p)["fr"], "Gam zou lé-tova", p)
        self.assertEqual(langs.find_idea("יאללה")["lang"], "ar")
        self.assertIsNone(langs.find_idea("Tout est pour le bien"))

    def test_spelling(self):
        it = langs.find_idea("Gam zou lé-tova")
        self.assertEqual(langs.spelling(it, "fr"), "Gam zou lé-tova")
        self.assertEqual(langs.spelling(it, "en"), "Gam zu letova")
        self.assertEqual(langs.spelling(it, "he"), "גם זו לטובה")
        self.assertEqual(langs.spelling(langs.find_idea("Habibi"), "he"), "חביבי")
        self.assertEqual(langs.spelling(langs.find_idea("Te quiero"), "he"), "Te quiero")

    def test_ideas_follow_occasion(self):
        self.assertIn("mariage", langs.ideas("he", "fr", "Pour le mariage de ma fille", n=1)[0]["tags"])
        for d in ("Pour la mariée", "Ma fille se marie", "Pour les jeunes mariés"):
            self.assertIn("mariage", langs.ideas("he", "fr", d, n=1)[0]["tags"], d)
        # « Marie » est un prénom, pas un mariage (même règle que le site).
        marie = langs.ideas("he", "fr", "Pour les 60 ans de Marie", n=3)
        self.assertTrue(all("anniv" in it["tags"] for it in marie), [it["fr"] for it in marie])
        # Une expression réservée à un évènement n'est proposée que s'il est cité (même règle que le site).
        self.assertNotIn("Evviva gli sposi", [it["fr"] for it in langs.mix_ideas("it", "fr", "Pour les 60 ans de Marie", n=20)])
        self.assertIn("Evviva gli sposi", [it["fr"] for it in langs.mix_ideas("it", "fr", "Le mariage de Paul", n=20)])
        self.assertNotIn("Happy birthday", [it["fr"] for it in langs.mix_ideas("en", "fr", "", n=20)])
        self.assertIn("Happy birthday", [it["fr"] for it in langs.mix_ideas("en", "fr", "Pour mes 60 ans", n=20)])
        # Aucune expression n'est « toujours première » (demande de Jonathan : pas d'expression fétiche).
        firsts = {langs.ideas("he", "fr", d, n=1)[0]["fr"] for d in ("", "Pour Léa", "Une chanson douce", "Pour Paul",
                                                                       "Pour nos voisins", "Un après-midi au parc")}
        self.assertGreater(len(firsts), 2)
        self.assertEqual(langs.ideas("he", "fr", "Pour Léa", n=3), langs.ideas("he", "fr", "Pour Léa", n=3))

    def test_mix_ideas_by_theme(self):
        hanouka = [it["fr"] for it in langs.mix_ideas("he", "fr", "Une chanson sur Hanouka avec quelques mots d'hébreu")]
        self.assertIn("'Hanouka", hanouka)
        self.assertIn("Sévivon", hanouka)
        self.assertIn("'Hag 'Hanouka saméa'h", hanouka)
        self.assertNotIn("Gam zou lé-tova", hanouka)
        pessah = [it["fr"] for it in langs.mix_ideas("he", "fr", "Le Séder de Pessa'h en famille")]
        self.assertIn("Pessa'h", pessah)
        self.assertFalse(set(pessah) & set(hanouka) - {"'Hag saméa'h"})
        # Une fête précise n'est jamais proposée pour une autre occasion.
        anniv = [it["fr"] for it in langs.mix_ideas("he", "fr", "Pour les 70 ans de ma mère")]
        self.assertNotIn("'Hanouka", anniv)
        self.assertNotIn("Kalla", anniv)
        self.assertIn("Ad méa vé-essrim", anniv)
        self.assertEqual(langs.theme_example("he", "fr", ""), "")
        self.assertIn("Hanouka", langs.theme_example("he", "fr", "Pour Hanouka"))
        # Les autres langues gardent les idées du site.
        self.assertEqual(langs.mix_ideas("en", "fr", "Pour l'anniversaire de maman", n=1)[0]["lang"], "en")

    def test_lexicon_phrases(self):
        it = langs.find_idea("חג חנוכה שמח")
        self.assertEqual((it["fr"], it["lang"]), ("'Hag 'Hanouka saméa'h", "he"))
        self.assertEqual(langs.find_idea("Chag Sameach")["fr"], "'Hag saméa'h")
        self.assertEqual(langs.find_idea("Gam zou lé-tova")["fr"], "Gam zou lé-tova")  # idée du site d'abord
        self.assertIsNone(langs.find_idea("Joyeuse fête de Hanouka maman"))
        # Mélange hébreu : les mots du lexique sont reconnus dans les paroles (graphie exacte seulement).
        found = [e["text"] for e in langs.expressions_in("[Chorus]\nCe soir c'est 'Hanouka, le sévivon tourne\n"
                                                         "Des mots doux pour toi", "fr", "he")]
        self.assertIn("Hanouka", found)
        self.assertIn("sévivon", found)
        self.assertNotIn("mots", found)


class Styles(unittest.TestCase):
    def test_french_unchanged(self):
        self.assertEqual(styles.caption("pop", "femme", "extra bit"),
                         "French pop, catchy melody, modern polished production, upbeat drums, synths, female lead vocal, "
                         "clear warm voice, French lyrics, clear intelligible vocals, extra bit")
        self.assertEqual(styles.query("Pour l'anniversaire de ma mère", "variete", "duo", "courte"),
                         "Une chanson en français de style French variété en duo homme et femme courte (environ 1 minute). "
                         "Pour l'anniversaire de ma mère")

    def test_hebrew_and_mix(self):
        cap = styles.caption("variete", "femme", None, "he")
        self.assertIn("Hebrew lyrics", cap)
        self.assertNotIn("French", cap)
        self.assertIn("French lyrics with a few Hebrew words", styles.caption("pop", None, None, "fr", "he"))
        self.assertNotIn("with a few", styles.caption("pop", None, None, "he", "he"))
        q = styles.query("", "pop", "femme", "courte", "fr", "he")
        self.assertTrue(q.startswith("Une chanson en français"))
        self.assertIn("quelques mots en hébreu écrits en lettres latines", q)
        self.assertNotIn("par exemple", q)  # aucune expression par défaut
        self.assertNotIn("Gam zou", q)
        q = styles.query("Une chanson sur Hanouka", "pop", "femme", "courte", "fr", "he")
        self.assertIn("Hanouka", q.split("Avec quelques mots")[1])
        self.assertTrue(styles.query("", None, None, "courte", "he").startswith("Une chanson en hébreu"))
        q = styles.query("", None, None, "courte", "he", "en")
        self.assertIn("alphabet hébreu sans nikoud", q)
        self.assertNotIn("anglais écrite en alphabet", q)  # l'anglais garde son orthographe d'origine


class LyricsPrompt(unittest.TestCase):
    def test_french_system_prompt_unchanged(self):
        # Empreinte du prompt système mesuré en M2 (code d'avant l'ajout de l'hébreu).
        digest = "ac4b666ebb9f6699f7e82f6d955923580df9a4b3413fabfeb49d3929d6da09ee"
        self.assertEqual(hashlib.sha256(lyrics.SYSTEM.encode()).hexdigest(), digest)
        self.assertEqual(lyrics.system_prompt("fr", ""), lyrics.SYSTEM)

    def test_french_brief_unchanged(self):
        p = {"description": "Pour les 60 ans de maman", "style": "pop", "voice": "femme", "duration": "courte",
             "phrases": ["Tout est pour le bien"], "avoid": ["Titre A"]}
        self.assertEqual(lyrics.brief(p), "\n".join([
            "Écris une chanson en français.", "Ce que je veux : Pour les 60 ans de maman", "Style musical : pop.",
            "Chantée par une chanteuse.", "Durée : courte, environ 1 minute.",
            "Structure exacte : [Verse 1] (4 vers), [Chorus] (4 vers), [Verse 2] (4 vers), [Chorus] (les mêmes 4 vers, mot pour mot).",
            "Phrases imposées : place chacune de ces phrases MOT POUR MOT dans les paroles, de préférence dans le refrain, "
            "et fais rimer les vers autour avec elles :\n- Tout est pour le bien",
            "Propose quelque chose de nouveau, différent de ces versions déjà proposées : « Titre A »."]))

    def test_hebrew_prompt(self):
        system = lyrics.system_prompt("he")
        self.assertIn("alphabet hébreu SANS nikoud", system)
        self.assertIn("TRADUCTION:", system)
        self.assertIn("Écris une chanson en hébreu.", lyrics.brief({"language": "he"}))
        self.assertEqual(lyrics.LANGS["he"], "hébreu")
        # Une expression connue, tapée en lettres latines, passe en alphabet hébreu dans une chanson en hébreu.
        self.assertIn("- גם זו לטובה", lyrics.brief({"language": "he", "phrases": ["Gam zou lé-tova"]}))

    def test_mix_prompt(self):
        system = lyrics.system_prompt("fr", "he")
        self.assertIn("lettres latines", system)
        self.assertIn("EXPRESSIONS:", system)
        b = lyrics.brief({"language": "fr", "mix": "he", "phrases": ["גם זו לטובה"], "description": "Pour maman"})
        self.assertTrue(b.startswith("Écris une chanson en français, avec quelques mots en hébreu glissés ici ou là."))
        self.assertIn("- Gam zou lé-tova\n", b)  # phrase hébraïque connue : donnée en lettres latines
        self.assertIn("« Gam zou lé-tova » : tout est pour le bien", b)
        self.assertIn("uniquement dans cette liste", b)
        self.assertIn("aucun en particulier n'est imposé", b)
        # Le thème choisit les idées ; sans mélange demandé, aucun mot étranger n'est demandé.
        b = lyrics.brief({"language": "fr", "mix": "he", "description": "Une chanson sur Hanouka"})
        self.assertIn("- 'Hanouka : Hanouka, la fête des lumières", b)
        self.assertNotIn("Gam zou", b)
        b = lyrics.brief({"language": "fr", "mix": "", "description": "Une chanson sur Hanouka"})
        self.assertNotIn("hébreu", b)
        self.assertNotIn("hébreu", lyrics.system_prompt("fr", "", "Une chanson sur Hanouka"))
        self.assertNotIn("par exemple", lyrics.system_prompt("fr", "he", ""))
        self.assertRegex(lyrics.system_prompt("fr", "he", "Pour Hanouka"), r"par exemple « [^»]*Hanouka")
        # « D'autres paroles » : la liste change d'ordre, sans expression fétiche.
        a = lyrics.brief({"language": "fr", "mix": "he", "description": "Pour Léa"})
        c = lyrics.brief({"language": "fr", "mix": "he", "description": "Pour Léa", "avoid": ["Titre A"]})
        self.assertNotEqual(a.split("Mots en hébreu")[1][:200], c.split("Mots en hébreu")[1][:200])
        b = lyrics.brief({"language": "fr", "mix": "he", "phrases": ["שלום לך אמא יקרה"]})
        self.assertIn("שלום לך אמא יקרה (écris-la en lettres latines", b)
        self.assertIn("par exemple", lyrics.brief({"language": "fr", "mix": "en"}))
        self.assertNotIn("EXPRESSIONS", lyrics.brief({"language": "fr", "mix": "fr"}))  # mélange = langue : ignoré

    def test_parse_extras(self):
        raw = ("TITRE: Tout est pour le bien\nMUSIQUE: warm pop\nEXPRESSIONS: Gam zou lé-tova | Mazal tov\n"
               "PAROLES:\n[Couplet]\nla la\n\n[Refrain]\nGam zou lé-tova, ho ho\n")
        r = lyrics.parse(raw)
        self.assertEqual(r["expressions"], ["Gam zou lé-tova", "Mazal tov"])
        self.assertEqual(r["lyrics"], "[Verse]\nla la\n\n[Chorus]\nGam zou lé-tova, ho ho")
        raw = ("TITRE: Ma maman\nMUSIQUE: ballad\nPAROLES:\n[Verse 1]\nאמא שלי\n\n[Chorus]\nגם זו לטובה\n"
               "TRADUCTION:\n[Verse 1]\nMa maman\n\n[Chorus]\nTout est pour le bien\n")
        r = lyrics.parse(raw)
        self.assertEqual(r["lyrics"], "[Verse 1]\nאמא שלי\n\n[Chorus]\nגם זו לטובה")
        self.assertEqual(r["translation"], "[Verse 1]\nMa maman\n\n[Chorus]\nTout est pour le bien")
        r = lyrics.parse("TITRE: A\nMUSIQUE: b\nPAROLES:\n[Couplet]\nla la")
        self.assertEqual(r, {"title": "A", "caption": "b", "lyrics": "[Verse]\nla la"})

    def test_parse_markdown_sans_paroles(self):
        # Réponse réelle de Ministral (2026-12-06) : en gras, sans « PAROLES: », avec un séparateur « --- ».
        raw = ("**TITRE:** *La Toupie qui danse*\n**MUSIQUE:** Folk-pop joyeux, accordéon\n\n---\n"
               "[Verse 1]\nSévivon qui tourne et qui rit,\n\n[Chorus]\n'Hag 'Hanouka saméa'h !\n")
        r = lyrics.parse(raw)
        self.assertEqual(r["title"], "La Toupie qui danse")
        self.assertEqual(r["caption"], "Folk-pop joyeux, accordéon")
        self.assertEqual(r["lyrics"], "[Verse 1]\nSévivon qui tourne et qui rit,\n\n[Chorus]\n'Hag 'Hanouka saméa'h !")
        for raw in ("## TITRE: A\n## MUSIQUE: b\n## PAROLES:\n[Verse]\nla la",
                    "TITRE : A\nMUSIQUE : b\nPAROLES :\n***\n[Verse]\nla la\n___",
                    "__TITRE__: A\n__MUSIQUE__: b\n**PAROLES:**\n[Verse]\nla la"):
            r = lyrics.parse(raw)
            self.assertEqual((r["title"], r["caption"], r["lyrics"]), ("A", "b", "[Verse]\nla la"), raw)
        # Un vers qui contient « titre » ou un tiret long reste intact.
        r = lyrics.parse("TITRE: A\nMUSIQUE: b\nPAROLES:\n[Verse]\nTon titre de gloire — pour toi\n-- la la")
        self.assertEqual(r["lyrics"], "[Verse]\nTon titre de gloire — pour toi\n-- la la")


    def test_parse_indications_de_jeu(self):
        # Réponse réelle de Ministral sur CPU (2026-12-06, description de test) : indications de jeu en tête, sur la
        # même ligne qu'une balise inconnue, et refrain entre astérisques. Rien de tout cela ne doit être chanté.
        raw = ("TITRE: Les Jours dorés\nMUSIQUE: ballade\nPAROLES:\n"
               "[Tune] *(comme une mélodie de guitare douce)*\n\n[Tune] *(voix + guitare)]\n\n"
               "[Tune] *(guitare seule, suspens)*\n\n[Tune] *(voix qui s’élève doucement)]*\n\n"
               "[Verse 1]\nLe fil de la canne frôle l’eau claire,\nTes mains savent l’art des silences,\n\n"
               "[Chorus]\n*Maintenant, c’est l’heure des jours dorés,*\n*T’es libre, mon ami.*\n")
        r = lyrics.parse(raw)
        self.assertEqual(r["lyrics"], "[Verse 1]\nLe fil de la canne frôle l’eau claire,\nTes mains savent l’art des "
                                      "silences,\n\n[Chorus]\nMaintenant, c’est l’heure des jours dorés,\nT’es libre, mon ami.")
        cases = {
            "[Chorus]\nJoyeux anniversaire (bis)\nLa la la x2": "[Chorus]\nJoyeux anniversaire\nLa la la",
            "[Chorus] Tous ensemble\n(x2)": "[Chorus]\nTous ensemble",
            "[Intro]\n(guitare)\n\n[Verse]\n(oh oh) on chante\nViens (pour toi) danser":
                "[Intro]\n\n[Verse]\n(oh oh) on chante\nViens (pour toi) danser",  # balise connue et chant gardés
            "[Verse]\n_doucement_ la nuit\n…\n[Ambiance]\nla mer": "[Verse]\ndoucement la nuit\n[Ambiance]\nla mer",
            "[Verse]\nאמא שלי (פזמון)\n(guitare)": "[Verse]\nאמא שלי (פזמון)",
        }
        for raw, want in cases.items():
            self.assertEqual(lyrics.strip_directions(raw), want, raw)
        r = lyrics.parse("TITRE: A\nMUSIQUE: b\nPAROLES:\n[Verse 1]\nאמא\nTRADUCTION:\n[Verse 1] *(voix douce)*\nMaman\n")
        self.assertEqual(r["translation"], "[Verse 1]\nMaman")

    def test_parentheses_chantees_gardees(self):
        # Revue du 2026-12-06 : ACE-Step chante les parenthèses comme des chœurs. Une parenthèse n'est retirée que si
        # tous ses mots sont des mots d'indication ; un écho qui contient « voix », « solo », « bis »... reste.
        sung = ["Écoute mon cœur (parle-moi)", "Ta douceur me berce (ta voix)", "On se retrouve (d'accord)",
                "Je t'attends (dans le silence)", "Cantiamo insieme (tutti insieme)", "Ti penso sempre (solo tu)",
                "Il nostro amore (il tempo vola)", "Te quiero (solo para ti)", "Wir sehen uns (bis bald)",
                "Watch the years (fade away)", "Une fois encore", "(oh oh) on chante"]
        for line in sung:
            self.assertEqual(lyrics.strip_directions("[Chorus]\n" + line), "[Chorus]\n" + line, line)
        self.assertEqual(lyrics.strip_directions("[Chorus]\n(Chœurs : on t'aime, on t'aime)"),
                         "[Chorus]\n(on t'aime, on t'aime)")  # étiquette retirée, chant gardé
        r = lyrics.parse("TITRE: A\nMUSIQUE: b\nPAROLES:\n[Chorus]\nאמא שלי\n(הקול שלך)\n"
                         "TRADUCTION:\n[Chorus]\nMa maman\n(ta voix)\n")
        self.assertEqual(r["translation"], "[Chorus]\nMa maman\n(ta voix)")  # la traduction garde l'écho

    def test_marques_de_repetition(self):
        cases = {"Toujours près de moi (2 fois)": "Toujours près de moi", "(deux fois)": "", "(×2)": "",
                 "Joyeux anniversaire X2": "Joyeux anniversaire", "x2": "", "×2": "", "Bis": "", "(Repeat)": "",
                 "(Répéter)": "", "Le temps (2x)": "Le temps", "(Instrumental break)": "", "On chante (refrain)": "On chante"}
        for line, want in cases.items():
            self.assertEqual(lyrics.strip_directions("[Chorus]\n" + line), ("[Chorus]\n" + want).strip(), line)
        self.assertEqual(lyrics.strip_directions("[Chorus] x2\nLa la"), "[Chorus]\nLa la")
        # Balises de structure d'ACE-Step gardées même sans vers ; balise inconnue sans vers retirée.
        self.assertEqual(lyrics.strip_directions("[Intro: Whistling]\n[Verse]\nLa la\n[Instrumental Break]\n[Tune]"),
                         "[Intro: Whistling]\n[Verse]\nLa la\n[Instrumental Break]")

    def test_phrases_et_expressions_protegees(self):
        # Une phrase demandée par la mère, ou une expression annoncée, mise en écho reste mot pour mot.
        self.assertEqual(lyrics.strip_directions("[Chorus]\nChaque soir (ta voix me berce)\nTu es là (bis)",
                                                 keep=["Ta voix me berce"]),
                         "[Chorus]\nChaque soir (ta voix me berce)\nTu es là")
        # « (tutti) » n'a que des mots d'indication : gardé seulement parce que c'est l'expression annoncée.
        r = lyrics.parse("TITRE: A\nMUSIQUE: b\nEXPRESSIONS: Tutti\nPAROLES:\n[Chorus]\nCantiamo (tutti)\nOtra (solo)")
        self.assertEqual(r["lyrics"], "[Chorus]\nCantiamo (tutti)\nOtra")
        self.assertEqual(r["expressions"], ["Tutti"])
        r = lyrics.parse("TITRE: A\nMUSIQUE: b\nPAROLES:\n[Chorus]\nToi (silence)", keep=["silence"])
        self.assertEqual(r["lyrics"], "[Chorus]\nToi (silence)")

    def test_write_protege_les_phrases_demandees(self):
        class Fake(lyrics.Ministral):
            def __init__(self):
                pass

            def generate(self, system, user, temperature=0.8, max_new_tokens=900):
                return "TITRE: A\nMUSIQUE: b\nPAROLES:\n[Chorus]\nChaque soir (doucement la musique)\nLa la (bis)", {}
        r, _ = Fake().write({"language": "fr", "phrases": ["Doucement la musique", " "]})
        self.assertEqual(r["lyrics"], "[Chorus]\nChaque soir (doucement la musique)\nLa la")
        r, _ = Fake().write({"language": "fr"})
        self.assertEqual(r["lyrics"], "[Chorus]\nChaque soir\nLa la")  # sans la demande : simple indication


class FakeTranscriber:
    """Renvoie une transcription fixée selon la langue demandée (aucun modèle)."""

    def __init__(self, by_language):
        self.by_language, self.calls = by_language, []

    def __call__(self, path, language="french"):
        self.calls.append(language)
        return self.by_language.get(language, ""), []


@unittest.skipIf(audio_qa is None, "numpy absent")
class AudioQa(unittest.TestCase):
    def setUp(self):
        self._sig, self._loud = audio_qa.signal_checks, audio_qa.loudness
        audio_qa.signal_checks = lambda path: {"duration_s": 60.0, "silence_ratio": 0.05, "longest_silence_s": 1.0,
                                               "leading_silence_s": 0.5, "trailing_silence_s": 1.0,
                                               "peak_dbfs": -1.0, "nan": False}
        audio_qa.loudness = lambda path: {}

    def tearDown(self):
        audio_qa.signal_checks, audio_qa.loudness = self._sig, self._loud

    def test_french_song_uses_french(self):
        tr = FakeTranscriber({"fr": "quand la pluie tombe sur nos fenêtres tu souris et tu dis tout bas"})
        rep = audio_qa.full_report("x.wav", "[Verse]\nQuand la pluie tombe sur nos fenêtres\nTu souris et tu dis tout bas", tr)
        self.assertEqual(tr.calls, ["fr"])
        self.assertEqual(rep["intelligibility"]["recall"], 1.0)
        self.assertEqual(rep["verdict"], {"pass": True, "issues": []})

    def test_mixed_song_not_penalized(self):
        fr_heard = ("quand la pluie tombe sur nos fenêtres tu souris et tu dis tout bas gamzu le tova tout est pour le bien "
                    "on avance ensemble main dans la main gamzu le tova demain sera doux l'amour est plus fort que tout")
        tr = FakeTranscriber({"fr": fr_heard, "he": "גם זו לטובה"})
        rep = audio_qa.full_report("x.wav", FR_MIX, tr, language="fr", mix="he", phrases=["Gam zou lé-tova"])
        self.assertEqual(tr.calls, ["fr", "he"])
        self.assertEqual(rep["intelligibility"]["recall"], 1.0)
        self.assertEqual(rep["intelligibility"]["excluded_words"], 8)
        self.assertEqual(rep["mix_heard"]["found"], 1)
        self.assertTrue(rep["verdict"]["pass"])

    def test_hebrew_threshold_is_a_warning(self):
        tr = FakeTranscriber({"he": "שלום"})
        rep = audio_qa.full_report("x.wav", "[Chorus]\nגם זו לטובה אמא שלי\nגם זו לטובה את האור שלי", tr, language="he")
        self.assertEqual(tr.calls, ["he"])
        self.assertIn("recall_words", rep["intelligibility"])
        self.assertFalse(rep["intelligibility"]["blocking"])
        self.assertTrue(rep["verdict"]["pass"])
        self.assertIn("paroles peu intelligibles", rep["verdict"]["warnings"])

    def test_language_vote(self):
        self.assertEqual(audio_qa.vote_language(["fr", "he", "he"]), "he")
        self.assertEqual(audio_qa.vote_language(["en", "fr", "he"]), "fr")  # égalité : la fenêtre du milieu
        self.assertIsNone(audio_qa.vote_language([]))
        self.assertEqual(audio_qa.transcript_lyrics([{"text": " la la "}, {"text": "la la"}, {"text": "ho"}]), "la la\nho")


if __name__ == "__main__":
    unittest.main()
