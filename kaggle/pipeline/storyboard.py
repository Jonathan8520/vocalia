"""Storyboard du clip (étapes E3 et E4 côté texte) : bible visuelle, plans par section, validation, réparations,
plan de secours, contrôle « personnes réelles et marques », assemblage des prompts FLUX.2 [klein] et Wan 2.2.

Principe (document de conception, sections 2.4, 2.5 et 3) : Python décide du temps, de la structure, des
réutilisations et des références ; le LLM (Ministral 3 8B, classe du job paroles) écrit des phrases courtes en
anglais dans des champs fermés ; Python valide, répare (deux fois au plus), remplace ce qui reste invalide par un
plan de secours déterministe, puis assemble les prompts par gabarits.

Appels au LLM : 1 « éléments de la demande » (s'il y a une description), 1 « bible », 1 par section unique à écrire
(les refrains repris par cuts.py ne sont pas redemandés), 0 ou 1 de couverture (must_show oublié), 1 « personnes
réelles et marques » (+ réécritures éventuelles). Le LLM est injectable : tout objet qui a
`generate(system, user, temperature=..., max_new_tokens=...)` (ou `chat(system, turns, ...)` pour les réparations
en plusieurs tours), ou une simple fonction `f(system, user, temperature, max_new_tokens)` ; la réponse est un texte
ou un couple (texte, stats). Un LLM absent, muet ou qui lève une exception donne un storyboard de secours complet.

Entrées (voir `build`) : paramètres du job clip (1.2), chronologie de timeline.py (2.2), segments et plans uniques de
cuts.py (2.3, 3.4). Sortie : storyboard.json (3.4).

Confidentialité : ce module manipule les descriptions et les paroles de la mère. Rien de leur contenu ne passe dans
le journal ni dans les statistiques (`stats` ne contient que des nombres et des codes) ; storyboard.json reste dans
la sortie privée du notebook Kaggle, jamais dans le dépôt."""
import gc
import json
import re
import time
import unicodedata

from .common import log
from .langs import IDEAS, LANGUAGES, NAMES_FR, TRANSLITERATED, forms, language_of, lexicon_idea, mix_of
from .textnorm import HE_LETTER, match_spans, skeleton, text_script, wed

# ---------------------------------------------------------------- formats, cadences, tailles

FPS_SRC, INTERP = 16, 2
FPS_OUT = FPS_SRC * INTERP  # 32 i/s
FORMATS = {  # (largeur, hauteur) : plans Wan 480p, images clés FLUX, sortie du montage
    "16:9": {"video": (832, 480), "key": (1248, 720), "out": (1280, 720)},
    "9:16": {"video": (480, 832), "key": (720, 1248), "out": (720, 1280)},
}
BODY_SIZE = (832, 1248)  # fiche « corps entier »
FACE_SIZE = (832, 1040)  # fiche « visage »
MAX_REFS = 3             # klein en accepte 4 (BFL) ; on en donne 3 au plus
SEED_REFS = 7100         # graines des fiches : base + 7100 + ...

# ---------------------------------------------------------------- styles visuels (3.6)

STYLES = {
    "realiste": {
        "name": "realistic live action",
        "LEAD": "A photorealistic cinematic film still, shot on 35mm film with a 50mm lens, natural skin texture, "
                "shallow depth of field.",
        "TAG": "photorealistic cinematic still, warm natural film colours, fine film grain.",
        "WAN": "Realistic live-action footage.",
        "HINT": "everyday real places, natural light; avoid extreme close-ups of hands",
        "POST": ""},
    "dessin-anime": {
        "name": "2D cartoon",
        "LEAD": "A frame from a hand-drawn 2D cartoon, clean bold outlines, flat cel shading, bright saturated "
                "colours, rounded friendly characters with big expressive eyes, simple painted backgrounds.",
        "TAG": "2D cel-shaded cartoon animation.",
        "WAN": "2D cartoon animation with smooth cel-animated motion.",
        "HINT": "playful, simple shapes, bright places",
        "POST": ""},
    "aquarelle": {
        "name": "watercolor",
        "LEAD": "A delicate watercolor painting on textured cold-press paper, soft wet-on-wet washes, visible pigment "
                "blooms and paper grain, a light pencil underdrawing.",
        "TAG": "loose watercolor illustration, airy light palette.",
        "WAN": "Watercolor animation, soft painterly motion.",
        "HINT": "gardens, sea, sky and flowers suit it",
        "POST": ""},
    "3d": {
        "name": "stylized 3D animation",
        "LEAD": "A still from a stylized 3D animated feature film, soft global illumination, subsurface scattering on "
                "skin, rounded stylized proportions, large expressive eyes, richly textured materials.",
        "TAG": "stylized 3D animation render, cinematic lighting.",
        "WAN": "Stylized 3D animated film, smooth character animation.",
        "HINT": "cosy, colourful, detailed sets",
        "POST": ""},
    "retro": {
        "name": "retro 1970s film",
        "LEAD": "A vintage late-1970s photograph on 35mm film, warm faded colours, soft focus, visible film grain, a "
                "slight light leak at the edge, period clothing and decor.",
        "TAG": "1970s analog film photo, warm colour cast.",
        "WAN": "Vintage 1970s Super 8 home-movie footage.",
        "HINT": "1970s-80s homes, cars, holidays",
        "POST": "curves=preset=vintage,noise=c0s=7:c0f=t"},
    "conte": {
        "name": "storybook fairy tale",
        "LEAD": "A storybook fairy-tale illustration in rich gouache, glowing warm light, tiny golden light particles "
                "floating in the air, lush flowers and curling vines, soft rounded shapes.",
        "TAG": "enchanted storybook illustration.",
        "WAN": "Storybook animation, gentle golden sparkles drifting in the air.",
        "HINT": "castles, enchanted forests in daylight, lanterns; never dark or scary",
        "POST": ""},
    "pastel": {
        "name": "soft pastel illustration",
        "LEAD": "A soft pastel illustration with gentle airbrushed gradients, a palette of blush pink, mint green, "
                "baby blue and lavender, low contrast, bright diffused light.",
        "TAG": "soft pastel illustration, dreamy high-key light.",
        "WAN": "Soft pastel animation, gentle floating motion.",
        "HINT": "soft, light, airy places",
        "POST": ""},
    "cinema": {
        "name": "black and white cinema",
        "LEAD": "A classic black and white film still, monochrome cinematography with rich silver tones, deep blacks, "
                "soft highlights and fine film grain.",
        "TAG": "elegant black and white cinema, high contrast.",
        "WAN": "Black and white film footage.",
        "HINT": "timeless places, elegant light",
        "POST": "hue=s=0"},
}
DEFAULT_STYLE = "realiste"
GRAY_KEY = {"cinema"}  # image clé convertie en niveaux de gris avant Wan (2.6)

# Ambiance de repli selon le style musical (si la bible n'en donne pas).
MOOD_BY_MUSIC = {
    "variete": "warm, nostalgic, sincere", "pop": "bright, joyful, lively", "ballade": "tender, intimate, emotional",
    "rock": "energetic, bold", "rap": "urban, confident, rhythmic", "electro": "vibrant, neon, festive",
    "jazz": "elegant, cosy, evening", "gospel": "radiant, uplifting, communal",
    "enfant": "playful, cheerful, colourful", "folk": "earthy, warm, outdoors", "disco": "glittering, festive, dancing",
    "reggae": "sunny, laid-back, warm", "bossa": "sunny, relaxed, seaside", "orchestral": "sweeping, grand, emotional",
}
DEFAULT_MOOD = "warm, gentle, joyful"
DEFAULT_LIGHT = "soft warm daylight, gentle shadows"
DEFAULT_PALETTE = ["warm gold", "soft green", "sky blue"]
MUSIC_EN = {
    "variete": "French variété", "pop": "pop", "ballade": "ballad", "rock": "pop rock", "rap": "hip hop",
    "electro": "electro pop", "jazz": "jazz", "gospel": "gospel", "enfant": "children's song", "folk": "acoustic folk",
    "disco": "disco", "reggae": "reggae", "bossa": "bossa nova", "orchestral": "orchestral pop",
}
VOICE_EN = {"femme": "a woman", "homme": "a man", "duo": "a man and a woman"}

# Lieux du storyboard de secours (aucun personnage) : toujours valides, avec un élément qui bouge.
FALLBACK_PLACES = [
    "a sunny flower garden with rose bushes, a white wooden bench and an old apple tree, late afternoon",
    "a quiet seaside with gentle waves, smooth grey rocks and a small lighthouse far away, at sunset",
    "a green meadow with tall grass, wild flowers and a big oak tree under a blue sky, in the morning",
]

# ---------------------------------------------------------------- vocabulaire fermé des plans (3.2.2)

SIZES = ("wide", "medium", "close", "detail")
CAMERAS = ("static", "push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "orbit", "follow")
ROLES = ("establishing", "story", "emotion", "detail", "climax")
SIZE_SYN = {
    "close-up": "close", "closeup": "close", "close up": "close", "cu": "close", "medium close-up": "close",
    "extreme close-up": "detail", "extreme closeup": "detail", "extreme close up": "detail", "macro": "detail",
    "insert": "detail", "detail shot": "detail", "establishing shot": "wide", "long shot": "wide",
    "wide shot": "wide", "full shot": "wide", "extreme wide": "wide", "mid shot": "medium", "medium shot": "medium",
    "mid": "medium", "medium wide": "medium", "american shot": "medium", "close shot": "close",
}
CAMERA_SYN = {
    "dolly in": "push_in", "zoom in": "push_in", "push in": "push_in", "push-in": "push_in", "slow push in": "push_in",
    "dolly out": "pull_out", "zoom out": "pull_out", "pull out": "pull_out", "pull back": "pull_out",
    "pull-out": "pull_out", "tracking": "follow", "tracking shot": "follow", "track": "follow", "follows": "follow",
    "arc": "orbit", "arc shot": "orbit", "circle": "orbit", "pan left": "pan_left", "pan right": "pan_right",
    "pan": "pan_right", "tilt up": "tilt_up", "tilt": "tilt_up", "still": "static", "fixed": "static",
    "locked": "static", "none": "static",
}
ROLE_SYN = {"establish": "establishing", "intro": "establishing", "narrative": "story", "action": "story",
            "emotional": "emotion", "feeling": "emotion", "insert": "detail", "close detail": "detail",
            "peak": "climax", "highlight": "climax"}
SIZE_WORDS = {"wide": "Wide shot:", "medium": "Medium shot:", "close": "Close-up:", "detail": "Detail close-up:"}
CAMERA_TEXT = {
    "static": "The camera stays still.", "push_in": "The camera slowly pushes in.",
    "pull_out": "The camera slowly pulls back.", "pan_left": "The camera pans slowly to the left.",
    "pan_right": "The camera pans slowly to the right.", "tilt_up": "The camera tilts up slowly.",
    "orbit": "The camera slowly circles around them.", "follow": "The camera tracks alongside them.",
}
COMPOSITION = {
    "16:9": "Horizontal cinematic composition.",
    "9:16": "Vertical composition, main subject and faces in the middle of the frame, with open space above and below.",
}
ROTATION = {"16:9": ["wide", "medium", "close", "medium", "wide", "detail"],
            "9:16": ["wide", "medium", "close", "medium", "close", "detail"]}

SOFT = "(order of the request)"  # problème souple : signalé en réparation, toléré ensuite
SECTION_LABELS = ("intro", "verse", "chorus", "bridge", "outro", "instrumental")
DEFAULT_INTENTS = {
    "intro": "set the place, the light and the mood; a first look at the characters",
    "verse": "simple everyday moments that tell the story",
    "chorus": "the heart of the song: the strongest, warmest feeling",
    "bridge": "a pause: a memory, a change of light or of place",
    "outro": "a calm farewell, the light softens",
    "instrumental": "a quiet moment around the motif",
}
DEFAULT_ENERGY = {"intro": "low", "verse": "medium", "chorus": "high", "bridge": "medium", "outro": "low",
                  "instrumental": "low"}
ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}

# ---------------------------------------------------------------- listes de contrôle (3.3.6)

FORBIDDEN = [
    "nude", "nudes", "naked", "nudity", "lingerie", "bikini", "bikinis", "swimsuit", "swimsuits", "swimwear",
    "bathing suit", "swimming costume", "blood", "bloody", "gore", "weapon", "weapons", "gun", "guns", "rifle",
    "pistol", "sword", "swords", "knife", "knives", "corpse", "corpses", "grave", "graves", "tombstone", "coffin",
    "cemetery", "funeral", "hospital", "cigarette", "cigarettes", "cigar", "smoking", "drunk", "drunken", "bottle",
    "bottles", "bar counter", "violence", "violent", "skull", "skeleton", "ghost", "ghosts", "monster", "monsters",
    "religious figure", "deity", "deities", "god", "gods", "goddess", "prophet", "prophets", "jesus", "christ",
    "buddha", "allah", "angel", "angels",
]
TEXT_OBJECTS = [
    "sign", "signs", "signboard", "banner", "banners", "poster", "posters", "newspaper", "newspapers", "book page",
    "book pages", "screen", "screens", "letter", "letters", "greeting card", "greeting cards", "birthday card",
    "postcard", "text", "texts", "word", "words", "written", "logo", "logos", "label", "labels", "lettering",
    "inscription", "inscriptions", "caption", "captions", "subtitle", "subtitles", "graffiti", "calligraphy",
]
DRINKS = re.compile(r"\b(?:(?:red|white|rosé|rose|sparkling) )?(?:wine|champagne|prosecco|beer|beers|cocktails?|"
                    r"alcohol(?:ic drinks?)?|liquor|whisky|whiskey|vodka)\b", re.I)
CHILD_WORDS = re.compile(r"\b(child|children|kid|kids|boy|boys|girl|girls|baby|babies|toddler|toddlers|infant|"
                         r"newborn|teen|teens|teenager|teenage|teenaged|schoolboy|schoolgirl|little one)\b", re.I)
NUM_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                         "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
AGE = re.compile(r"\b(\d{1,3}|[a-z]+)[\s-]*(?:years?|yrs?)[\s-]*old\b|\b(?:aged?|of about|of around|around|about)\s+"
                 r"(\d{1,3}|[a-z]+)\b", re.I)
CHILD_UNSAFE = re.compile(r"\b(bath|baths|bathtub|bathing|bathroom|shower|showers|bedroom|in bed|into bed|on the bed|"
                          r"undress\w*|diapers?|nappy|nappies|underwear)\b", re.I)
SINGING = re.compile(r"\b(sing|sings|singing|sang|sung|singer|singers|chant|chants|chanting|microphone|microphones|"
                     r"mic|karaoke|lip[- ]?sync\w*|lyrics)\b"
                     r"|\b(speak|speaks|speaking|talk|talks|talking|say|says|saying|whispers?|whispering)\b[^.]*"
                     r"\b(camera|viewer|audience)\b", re.I)
BIG_ACTIONS = re.compile(r"\b(run|runs|running|ran|jump|jumps|jumping|jumped|leaps?|leaping|fight\w*|crowds?|crowded|"
                         r"race|races|racing|sprint\w*|chase|chases|chasing)\b", re.I)
PRECISE_HANDS = re.compile(r"\b(piano|guitar|violin|cello|flute|ukulele|accordion|instrument|instruments|keyboard|"
                           r"writes|write|writing|pen|pencil|knit|knits|knitting|sews|sewing|needle|typing|types)\b",
                           re.I)
ORIGIN = re.compile(r"\b(jewish|jew|jews|muslim|muslims|christian|catholic|protestant|arab|arabs|african|asian|"
                    r"european|caucasian|latino|latina|hispanic|israeli|moroccan|algerian|tunisian|french|"
                    r"north african|middle eastern|ethnic|ethnicity|nationality|race|skin tone|"
                    r"(?:dark|fair|pale|olive|tanned|brown|black|white|light)[- ]skinned|"
                    r"(?:dark|fair|pale|olive|tanned|brown|black|white|light) skin)\b", re.I)
SKIN = re.compile(r"\b((?:dark|fair|pale|olive|tanned|brown|black|white|light)[- ]skinned|"
                  r"(?:dark|fair|pale|olive|tanned|brown|black|white|light) skin|skin tone|ethnic\w*)\b", re.I)
EN_FUNCTION = {"the", "a", "an", "and", "of", "in", "on", "at", "to", "with", "her", "his", "their", "its", "is",
               "are", "from", "by", "into", "while", "as", "over", "under", "near", "for", "them", "they", "it"}
FR_FUNCTION = {"le", "la", "les", "des", "une", "est", "et", "avec", "dans", "sur", "du", "au", "aux", "sous", "qui",
               "que", "pour", "son", "sa", "ses", "il", "elle", "ils", "elles", "un"}

# Rôles fréquents : jamais pris pour des prénoms, même si le LLM les met dans « names ».
ROLE_WORDS = {
    "grandmother", "grandma", "granny", "nana", "grandfather", "grandpa", "granddad", "mother", "mom", "mum", "mommy",
    "mama", "father", "dad", "daddy", "papa", "sister", "brother", "baby", "son", "daughter", "aunt", "uncle",
    "friend", "love", "darling", "sweetheart", "honey", "child", "kid", "boy", "girl", "woman", "man", "bride",
    "groom", "wife", "husband", "family", "maman", "papa", "mamie", "mamy", "papi", "papy", "mémé", "pépé", "tata",
    "tonton", "tatie", "chéri", "chérie", "bébé",
}
# Mots souvent écrits avec une majuscule qui ne sont pas des prénoms (français et anglais).
COMMON_CAPS = {
    "je", "j", "tu", "il", "elle", "on", "nous", "vous", "ils", "elles", "le", "la", "les", "l", "un", "une", "des",
    "du", "de", "d", "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses", "notre", "nos", "votre", "vos", "leur",
    "leurs", "ce", "cet", "cette", "ces", "et", "ou", "mais", "donc", "car", "ni", "or", "quand", "si", "comme", "avec",
    "pour", "dans", "sur", "sous", "chez", "par", "en", "toi", "moi", "lui", "eux", "tout", "toute", "tous", "toutes",
    "oui", "non", "oh", "ah", "eh", "ô", "bon", "bonne", "joyeux", "joyeuse", "bravo", "merci", "bienvenue",
    "félicitations", "maman", "papa", "mamie", "mamy", "papi", "papy", "mémé", "pépé", "tata", "tonton", "tatie",
    "grand", "grande", "dieu", "seigneur", "hachem", "noël", "pâques", "nouvel", "an", "saint", "sainte",
    "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche", "janvier", "février", "mars", "avril",
    "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre", "refrain", "couplet", "pont",
    "intro", "outro", "verse", "chorus", "bridge", "i", "you", "he", "she", "we", "they", "the", "a", "an", "my",
    "your", "our", "happy", "birthday", "love", "mom", "dad", "oui", "toujours", "jamais", "ici", "là", "voici",
    "voilà", "chanson", "clip", "vidéo", "photo", "style",
}
# Prénoms qui sont aussi des noms communs : comparés en respectant la casse (« Rose » refusé, « climbing roses » non).
NOUN_NAMES = {
    "rose", "ambre", "jade", "olive", "violette", "pierre", "lila", "prune", "marguerite", "capucine", "clementine",
    "perle", "iris", "victoire", "celeste", "ange", "aurore", "colombe", "fleur", "constance", "prudence", "joy",
    "hope", "faith", "grace", "sky", "summer", "may", "june", "april", "august", "dawn", "ruby", "jasmine", "violet",
    "amber", "pearl", "ivy", "holly", "hazel", "robin", "will", "mark", "bill", "art", "jack", "sunny", "star",
    "ocean", "honey", "daisy", "lily", "poppy", "sage", "river", "rain", "autumn", "winter", "melody", "harmony",
    "eden", "noel", "page", "frank", "grant", "chase", "hunter", "mason", "carter", "dolly", "bijou", "cerise",
    "flora", "luna", "sol", "noa", "ella", "lou", "max", "leo", "tom", "jean",
}
# Prénoms courants (détectés même écrits en minuscules dans une description tapée au téléphone).
FIRST_NAMES = set("""
jeanne marie anne louise lea léa emma chloe chloé manon camille sarah julie lucie laura alice juliette ines inès
zoe zoé jade lina mila rose anna eva ambre louna lola nina agathe charlotte margaux mathilde elise élise clara
pauline marion claire sophie isabelle nathalie sylvie catherine christine martine francoise françoise monique
nicole michele michèle danielle josiane brigitte chantal colette denise simone suzanne yvette ginette odette
mireille paulette jacqueline annie evelyne évelyne corinne valerie valérie sandrine celine céline aurelie aurélie
emilie émilie stephanie stéphanie caroline virginie delphine helene hélène beatrice béatrice veronique véronique
jean pierre paul jacques michel andre andré philippe alain bernard patrick daniel christian rene rené gerard gérard
claude marcel robert roger louis henri georges lucien maurice raymond fernand francois françois nicolas thomas
julien antoine alexandre maxime hugo lucas gabriel raphael raphaël arthur jules leo léo adam louis noah noa nathan
ethan mathis enzo theo théo tom sacha paul victor martin samuel benjamin simon david elie élie salomon haim haïm
yael yaël myriam miriam rachel rebecca esther judith deborah déborah hannah hanna tamar noemie noémie eden shirel
dvora avraham abraham isaac jacob moise moïse aaron yossef joseph mordechai yehouda yehuda ariel liam eliott
elliott timeo timéo kylian romain kevin kévin sebastien sébastien frederic frédéric olivier laurent vincent eric éric
mathieu matthieu guillaume florian quentin baptiste clement clément lilou capucine apolline victoire romane alix
""".split())

# ---------------------------------------------------------------- prompts système (3.3)

SYSTEM_BIBLE = """You are the art director of a short music video made as a gift for a family. You read a song and, when there is one, the request of the person who ordered the video. You write the visual bible: who we see, where, in which light and colours. Another step will write the shots.

RULES
0. Priorities, in this order: the protection of children (rule 9) comes before the request; the request comes before the style rules.
1. The request comes first after rule 0. Every person, animal, place, object, season or activity it mentions must be in the bible, in the order it gives them, and listed in "must_show". Never contradict it.
2. Without a request, take your ideas from the song description, then from the lyrics. Words in square brackets after a foreign expression give its meaning: show that meaning, never the expression itself.
3. The "I" of the lyrics is usually the person who offers the song; the "you" is the person it is for.
4. Lyrics are often metaphors: turn their feeling into simple situations a camera can film (a walk, a meal, a hug, a gift, a dance, a landscape at a given hour), never into word-for-word illustrations.
5. At most 3 characters (0 is allowed) and at most 3 places. Fewer is better. A character may be an animal.
6. A character "look" is one line of 12 to 30 words: apparent age, build, hair (colour, length, style), one everyday outfit that covers the body with its colours, one accessory. The same outfit for the whole video.
7. A place "look" is one line of 12 to 30 words: what it is, three concrete visual elements, the time of day.
8. Never a name, a nationality, a real or famous person, or a character, studio or brand from films, books, games or advertising. People are described by their role ("the grandmother", "a girl of about six"). Never describe a person's origin, religion or ethnic features. Show a culture only through objects, food, light and places (candles, a festive table, a menorah, lanterns), and only if the request or the song mentions it. No religious figure, deity or prophet.
9. Gentle and family-friendly: no violence, weapon, blood, nudity, swimsuit, cigarette, danger, scary creature, hospital or grave. Drinks: adults may raise glasses of a sparkling drink for a toast, without bottles or labels; never alcohol in a shot with a child, and never drunkenness. For a song of remembrance, show soft images: light, flowers, an empty bench, old objects.
10. No written words anywhere: cakes, cards, gifts, books, signs and screens are plain, with smooth surfaces.
11. If lyrics are given with a French translation, use the translation for their meaning.
12. Describe what is there, never what is absent: write "an empty, quiet garden", not "a garden with nobody".
13. In "names", list every first name or nickname found in the request, the song description or the lyrics, with its usual spellings in Latin letters. Never use these names anywhere else.
14. All values in English. Short sentences. JSON only, with exactly these keys:
{"logline": "...", "mood": "3 to 6 words", "light": "...", "palette": ["...", "...", "..."], "characters": [{"id": "C1", "role": "...", "look": "..."}], "places": [{"id": "P1", "look": "..."}], "motif": "...", "must_show": [{"what": "...", "ids": ["C1", "P1"]}], "arc": {"intro": "...", "verse": "...", "chorus": "...", "bridge": "...", "outro": "..."}, "names": ["..."]}"""

SYSTEM_SECTION = """You are the director of a short family music video. You receive the bible of the video and one section of the song, already cut into numbered shots of 2.5 to 5 seconds. For each shot you write what the camera sees.

RULES
1. One entry per shot number listed, in the same order, nothing else.
2. "chars": ids of the visible characters (0, 1 or 2, from the bible). "place": one place id from the bible.
3. "image": the first frame, one sentence in English, 10 to 35 words. Name characters only with their tags {C1}, {C2}: never describe their face, hair or clothes (added automatically). Say what they do at that instant, where they are in the frame, and one element of the place.
4. "motion": what happens during the shot, one sentence in English, 6 to 25 words, with the same tags. One simple, gentle action (walks, turns the head, smiles, hugs, waves, pours, blows out candles, hair moving in the wind, petals falling). No running, jumping, fighting, crowd, nor change of place.
5. "size": wide, medium, close or detail. "camera": static, push_in, pull_out, pan_left, pan_right, tilt_up, orbit or follow. Follow the suggested sizes when given; never the same size three times in a row.
6. "role": establishing, story, emotion, detail or climax. The first shot of the video is establishing; the last chorus contains the climax.
7. Show the feeling of the lines sung during the shot, not their words. Nobody sings or speaks to the camera. No written words, signs or screens.
8. Hands doing precise work (instruments, writing, knitting) only in wide or medium shots.
9. Stay inside the bible: same characters, same places, same light; follow the section intent.
10. JSON only: {"shots": [{"n": 1, "chars": ["C1"], "place": "P1", "size": "wide", "camera": "push_in", "role": "establishing", "image": "...", "motion": "..."}]}"""

SYSTEM_REALNESS = """Task: decide whether each numbered line names or describes a real, recognisable person (celebrity, politician, athlete, influencer, historical figure), a character from films, series, books, comics or games, a religious figure, deity or prophet, a trademarked brand or logo, or describes a person by their origin, religion or ethnic features. General descriptions of age, hair or clothes are not enough.
Answer with JSON only: {"flagged": [numbers]}. If nothing is flagged: {"flagged": []}."""

SYSTEM_ITEMS = """List the concrete visual elements of this request: people (by role), animals, places, objects, seasons, activities. One short English noun phrase each, in the order of the request. Ignore feelings and abstract ideas.
Answer JSON only: {"items": ["...", "..."]}"""

HEBREW_NOTE = "may be in Hebrew: rely on the request and the music description first"
CONTEMPLATIVE_NOTE = "NOTE: no lyrics and no request. Make a contemplative journey: no character, three places, one " \
                     "recurring motif."
REALNESS_FIX = "it names or describes a real person, a famous character, a brand or a person's origin or religion: " \
               "describe an ordinary, generic scene instead"

TEMPERATURE = {"items": 0.0, "bible": 0.7, "section": 0.5, "repair": 0.2, "realness": 0.0}
MAX_TOKENS = {"items": 200, "bible": 1200, "realness": 200}


def section_max_tokens(n):
    return 160 * n + 100


# ---------------------------------------------------------------- outils de texte


def _fold(s):
    """Sans accents, minuscules."""
    s = unicodedata.normalize("NFD", str(s or ""))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().replace("œ", "oe").replace("æ", "ae")


def _unaccent(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _clean(s):
    """Texte d'une ligne : espaces normalisés, guillemets droits."""
    s = str(s or "").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip()


def _wc(s):
    return len(re.findall(r"[^\W_]+(?:'[^\W_]+)?|\{C\d\}", s or ""))


def _cut(text, maxlen):
    """Coupe un texte trop long à la fin d'une phrase (sinon d'une proposition, sinon d'un mot)."""
    text = _clean(text)
    if len(text) <= maxlen:
        return text
    head = text[:maxlen]
    for pat in (r"[.!?](?=\s|$)", r"[,;:](?=\s|$)", r"\s"):
        ends = [m.end() for m in re.finditer(pat, head)]
        if ends and ends[-1] >= maxlen * 0.5:
            out = head[:ends[-1]].rstrip(" ,;:")
            return out if out.endswith((".", "!", "?")) else out + "."
    return head.rstrip() + "."


def _period(s):
    s = _clean(s).rstrip(" ,;:")
    if not s:
        return ""
    return s if s.endswith((".", "!", "?")) else s + "."


def _cap(s):
    return s[:1].upper() + s[1:] if s else s


def _decap(s):
    """Première lettre en minuscule, sauf sigle ou balise (« The garden » -> « the garden »)."""
    if len(s) > 1 and s[0].isupper() and not s[1].isupper():
        return s[0].lower() + s[1:]
    return s


def _phrase_re(phrase):
    body = r"\s+".join(re.escape(w) for w in phrase.split())
    return re.compile(r"(?<![\w-])" + body + r"(?![\w-])", re.I)


_RE_CACHE = {}


def _find_words(text, words):
    """Mots ou expressions de `words` présents dans le texte (mot entier, casse ignorée)."""
    out = []
    for w in words:
        rx = _RE_CACHE.get(w)
        if rx is None:
            rx = _RE_CACHE[w] = _phrase_re(w)
        if rx.search(text or ""):
            out.append(w)
    return out


def _is_english(text, need_function_word=False):
    """Anglais : au moins 90 % de lettres ASCII et pas plus de mots-outils français qu'anglais ; pour une phrase
    (champ « image »), au moins un mot-outil anglais (the, a, and, of, in...). Les listes à virgules des looks n'en
    ont souvent aucun."""
    letters = [c for c in text or "" if c.isalpha()]
    if not letters:
        return False
    if sum(c.isascii() for c in letters) / len(letters) < 0.9:
        return False
    ws = re.findall(r"[a-zà-ÿ']+", (text or "").lower())
    en = sum(w in EN_FUNCTION for w in ws)
    fr = sum(w in FR_FUNCTION for w in ws)
    return en >= fr and (en >= 1 or not need_function_word)


# ---------------------------------------------------------------- JSON tolérant


def _close_json(s):
    """Ferme les chaînes, tableaux et objets laissés ouverts (réponse tronquée)."""
    stack, in_str, esc = [], False, False
    for c in s:
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]" and stack:
            stack.pop()
    out = s + ('"' if in_str else "")
    out = re.sub(r"[\s,]+$", "", out)
    if out.endswith(":"):
        out += " null"
    out += "".join(reversed(stack))
    return re.sub(r",\s*([}\]])", r"\1", out)


def _repair_json(text):
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        return None
    s = text[min(starts):]
    s = s.replace("“", '"').replace("”", '"').replace("’", "'")
    s = re.sub(r",\s*([}\]])", r"\1", s)
    cuts = [len(s)] + sorted((m.end() for m in re.finditer(r"[}\]]", s)), reverse=True)[:40]
    for cut in cuts:
        try:
            return json.loads(_close_json(s[:cut]))
        except Exception:
            continue
    return None


def parse_json(text):
    """Objet JSON d'une réponse de LLM : json.loads, sinon json_repair (s'il est installé), sinon réparation maison
    (bloc de code, texte autour, virgules en trop, guillemets typographiques, réponse tronquée). None si rien."""
    if text is None:
        return None
    t = str(text).strip()
    if not t:
        return None
    t = re.sub(r"```[a-zA-Z]*", "", t).strip()
    cands = [t]
    a, b = t.find("{"), t.rfind("}")
    if 0 <= a < b:
        cands.append(t[a:b + 1])
    for c in cands:
        try:
            return json.loads(c)
        except Exception:
            pass
    try:
        import json_repair  # MIT, installé sur Kaggle (2.0) ; facultatif ici
        obj = json_repair.loads(t)
        if isinstance(obj, (dict, list)) and obj:
            return obj
    except Exception:
        pass
    return _repair_json(t)


# ---------------------------------------------------------------- appels au LLM


class _Caller:
    """Adaptateur commun à Ministral (lyrics.Ministral), à un faux LLM de test ou à une simple fonction.
    Ne lève jamais : un échec donne une réponse vide (le storyboard passe alors au secours) et une ligne de stats."""

    def __init__(self, llm, stats):
        self.llm = llm
        self.stats = stats

    def __call__(self, kind, system, user, temperature, max_new_tokens, history=()):
        rec = {"kind": kind, "max_new_tokens": int(max_new_tokens)}
        t0 = time.time()
        text, info = "", {}
        if self.llm is None:
            rec["skipped"] = True
        else:
            try:
                if history and hasattr(self.llm, "chat"):
                    turns = [("user", user)]
                    for answer, fix in history:
                        turns += [("assistant", answer or "(empty)"), ("user", fix)]
                    r = self.llm.chat(system, turns, temperature=temperature, max_new_tokens=max_new_tokens)
                else:
                    u = user
                    for answer, fix in history:  # LLM à un seul tour : la réponse fautive est recopiée dans la demande
                        u += f"\n\nYOUR PREVIOUS ANSWER:\n{answer or '(empty)'}\n\n{fix}"
                    if hasattr(self.llm, "generate"):
                        r = self.llm.generate(system, u, temperature=temperature, max_new_tokens=max_new_tokens)
                    else:
                        r = self.llm(system, u, temperature, max_new_tokens)
                text, info = r if isinstance(r, tuple) else (r, {})
            except Exception as e:  # mémoire GPU, modèle absent... : secours plutôt qu'un clip perdu
                rec["error"] = type(e).__name__
        text = text if isinstance(text, str) else ("" if text is None else str(text))
        info = info if isinstance(info, dict) else {}
        rec["seconds"] = round(float(info.get("seconds") or (time.time() - t0)), 2)
        if info.get("tokens") is not None:
            rec["tokens"] = int(info["tokens"])
            rec["truncated"] = rec["tokens"] >= max_new_tokens
        if info.get("tokens_per_s") is not None:
            rec["tokens_per_s"] = info["tokens_per_s"]
        rec["empty"] = not text.strip()
        self.stats.setdefault("calls", []).append(rec)
        return text


def _caller(llm, ctx):
    if isinstance(llm, _Caller):
        return llm
    return _Caller(llm, ctx["stats"] if ctx else new_stats())


def repair_message(problems, limit=14):
    """Message de réparation (3.3.3)."""
    ps = list(dict.fromkeys(problems))
    lines = [f"- {p}" for p in ps[:limit]]
    if len(ps) > limit:
        lines.append(f"- and {len(ps) - limit} similar problems")
    return "Your JSON has these problems:\n" + "\n".join(lines) + \
           "\nWrite the whole JSON again, fixing only these problems."


def load_llm():
    """Ministral 3 8B du job paroles (lyrics.Ministral, réutilisé sans modification), avec deux ajouts pour le
    storyboard : conversation en plusieurs tours (réparations) et décodage glouton à température 0."""
    return _story_class()()


def _story_class():
    try:
        from .lyrics import Ministral
    except Exception as e:  # adaptateur : la classe a changé de nom ou de module dans lyrics.py
        raise RuntimeError(f"classe Ministral introuvable dans lyrics.py ({type(e).__name__})")

    class StoryMinistral(Ministral):
        def chat(self, system, turns, temperature=0.5, max_new_tokens=900):
            import torch
            msgs = [{"role": "system", "content": system}] + [{"role": r, "content": c} for r, c in turns]
            kw = dict(add_generation_prompt=True, return_tensors="pt", return_dict=True,
                      **getattr(self, "template_kwargs", {}))
            try:
                enc = self.tok.apply_chat_template(msgs, **kw)
            except Exception:
                msgs = [{"role": m["role"], "content": [{"type": "text", "text": m["content"]}]} for m in msgs]
                enc = self.tok.apply_chat_template(msgs, **kw)
            enc = {k: v.to(self.model.device) for k, v in enc.items()}
            gen = dict(max_new_tokens=max_new_tokens, pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
            if temperature and temperature > 0:
                gen.update(do_sample=True, temperature=temperature, top_p=0.95)
            else:
                gen.update(do_sample=False)
            t = time.time()
            with torch.inference_mode():
                out = self.model.generate(**enc, **gen)
            new = out[0, enc["input_ids"].shape[1]:]
            dt = time.time() - t
            return self.tok.decode(new, skip_special_tokens=True), {
                "tokens": int(new.shape[0]), "seconds": round(dt, 1),
                "tokens_per_s": round(new.shape[0] / max(dt, 1e-3), 1)}

        def generate(self, system, user, temperature=0.5, max_new_tokens=900):
            return self.chat(system, [("user", user)], temperature, max_new_tokens)

    return StoryMinistral


def unload(llm):
    """Libère le modèle (2.4, étape 6)."""
    for attr in ("model", "tok"):
        if hasattr(llm, attr):
            try:
                delattr(llm, attr)
            except Exception:
                pass
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def new_stats():
    return {"calls": [], "valid_first": 0, "json_first": 0, "asked": 0, "repairs": 0, "fallback_shots": 0,
            "warnings": []}


def _warn(ctx, code):
    """Avertissement sans contenu personnel (code seulement)."""
    if ctx is not None:
        ws = ctx["stats"].setdefault("warnings", [])
        if code not in ws:
            ws.append(code)


# ---------------------------------------------------------------- expressions, titres, prénoms


def _expression_candidates(language, mix):
    """(graphies, langue, tolérant, sens) des expressions connues à repérer dans les textes de la mère."""
    cands = []
    for lang, items in IDEAS.items():
        if lang == language:
            continue
        if lang not in TRANSLITERATED and lang != mix:
            continue
        for it in items:
            cands.append((forms(it), lang, lang == mix and lang in TRANSLITERATED, it["sens"]))
    if mix == "he" or language == "he":
        try:
            from .pronounce import load_lexicon
            for e in load_lexicon().entries:
                if e.get("seul", True) or " " in e["affichage"]:
                    it = lexicon_idea(e)
                    cands.append((forms(it), "he", False, it["sens"]))
        except Exception:  # lexique absent : les idées du site suffisent
            pass
    cands.sort(key=lambda c: -max(len(f) for f in c[0]))
    return cands


def annotate_expressions(text, language="fr", mix=""):
    """Annote chaque expression connue avec son sens (langs.IDEAS ou lexique hébreu) :
    « Gam zou lé-tova » -> « Gam zou lé-tova [hébreu : « tout est pour le bien »] ».
    Renvoie (texte annoté, toutes les graphies des expressions trouvées), graphies à interdire dans les prompts."""
    if not text:
        return text or "", set()
    cands = _expression_candidates(language, mix)
    found, out_lines = set(), []
    for line in str(text).split("\n"):
        spans = []
        for fs, lang, tolerant, sens in cands:
            for f in fs:
                for s, e in match_spans(line, f, tolerant):
                    if any(s < b and a < e for a, b, _ in spans):
                        continue
                    spans.append((s, e, (lang, sens)))
                    found.update(fs)
        for s, e, (lang, sens) in sorted(spans, reverse=True):
            while e > s and line[e - 1] in ",.;:!?»\"')…":
                e -= 1
            if line[e:].lstrip().startswith("["):
                continue
            line = f"{line[:e]} [{NAMES_FR.get(lang, lang)} : « {sens} »]{line[e:]}"
        out_lines.append(line)
    return "\n".join(out_lines), found


# Titre d'un import : le Worker envoie déjà un titre propre (celui qu'elle a tapé, sinon cleanImportTitle du nom de
# fichier). Seul un titre resté nom de fichier (vieil import) est nettoyé ici, avec exactement la règle du Worker
# (worker/src/engine.js, cleanImportTitle ; mêmes essais dans test_clip_storyboard).
_AUDIO_FILE = re.compile(r"\.(?:mp3|m4a|wav|ogg|oga|opus|webm|flac|aac|mp4)\Z", re.I)
_W_EXT = re.compile(r"\.[a-z0-9]{2,4}\Z", re.I)
_W_TRACK = re.compile(r"^(?:(?:track|piste)[\s_]*[0-9]{1,3}|[0-9]{1,3}(?=[\s_]*[-–—._)])|0[0-9](?=[\s_]))"
                      r"[\s_]*[-–—._):]*[\s_]*", re.I)
_W_TAIL = re.compile(r"\s+[-–—]\s+(?:remaster(?:ed)?|live|version|radio edit|edit|mix)(?![A-Za-z0-9_])[^-–—]*\Z", re.I)
_W_JUNK = re.compile(r"\s*[(\[](?:official|officiel|officielle|clip|lyrics?|paroles|audio|vid[eé]o|hd|hq|4k|"
                     r"remaster(?:ed)?)[^)\]]*[)\]]\s*\Z", re.I)


def clean_import_title(file_name):
    """Portage exact de cleanImportTitle du Worker : sans extension, numéro de piste, « Artiste - », tirets bas ni
    mention de plateforme ; « 99 Luftballons » garde son nombre ; 80 caractères au plus."""
    t = _W_EXT.sub("", str(file_name or ""), count=1).strip()
    t = _W_TRACK.sub("", t, count=1)
    t = re.sub(r"\s+", " ", re.sub(r"_+", " ", t)).strip()
    t = _W_TAIL.sub("", t, count=1)
    t = _W_JUNK.sub("", t, count=1)
    parts = re.split(r"\s+[-–—]\s+", t)
    if len(parts) > 1 and "".join(parts[1:]).strip():
        t = " - ".join(parts[1:])
    t = re.sub(r"^[\s\-–—.]+|[\s\-–—.]+\Z", "", t)
    return t.replace("\x00", "").strip()[:80]


def import_title(title):
    """Titre d'un import tel que le Worker l'envoie ; nettoyé (règle du Worker) seulement s'il est resté un nom de
    fichier audio."""
    t = str(title or "").strip()
    return clean_import_title(t) if _AUDIO_FILE.search(t) else t


_WORD_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")


def private_names(*texts, llm_names=()):
    """Prénoms à ne jamais écrire dans un prompt (3.3.6, point 5) :
    (a) mots à majuscule hors début de phrase dans les textes donnés, et prénoms courants écrits en minuscules,
        moins une liste de mots courants ;
    (b) le champ `names` de la bible (llm_names), sauf les mots de rôle (« grandma ») ;
    les mots en alphabet hébreu sont gardés tels quels (comparaison par squelette, voir _hebrew_skeletons)."""
    names = set()
    for text in texts:
        for sentence in re.split(r"[.!?…:;\n«»\"()\[\]]+", str(text or "")):
            for i, m in enumerate(_WORD_RE.finditer(sentence)):
                w = m.group().strip("'’-")
                if len(w) < 2:
                    continue
                parts = [w] + [x for x in re.split(r"['’-]", w) if len(x) >= 2]
                for x in parts:
                    low = x.lower()
                    if low in COMMON_CAPS or _fold(x) in COMMON_CAPS:
                        continue
                    if HE_LETTER.search(x):
                        continue
                    if (i > 0 and x[:1].isupper()) or _fold(x) in FIRST_NAMES:
                        names.add(x)
    for n in llm_names or ():
        n = _clean(n)
        if not n or len(n) > 40 or _fold(n) in ROLE_WORDS or _fold(n) in COMMON_CAPS:
            continue
        for x in re.split(r"[\s]+", n):
            if len(x) >= 2 and _fold(x) not in ROLE_WORDS and _fold(x) not in COMMON_CAPS:
                names.add(x)
    return names


def _hebrew_skeletons(*texts, exclude=()):
    """Squelettes consonantiques (≥ 3 consonnes) des mots en alphabet hébreu des textes, hors expressions connues."""
    skip = {w for f in exclude for w in re.split(r"[\s\-\u05be]+", _fold(f)) if w}
    out = set()
    for text in texts:
        for m in re.finditer(r"[א-תװ-״'\"]+", str(text or "")):
            w = m.group().strip("'\"")
            if not HE_LETTER.search(w) or _fold(w) in skip:
                continue
            sk = skeleton(w)
            if len(sk) >= 3:
                out.add(sk)
    return out


def _name_hits(text, ctx):
    """Prénoms privés trouvés dans un texte (liste vide si aucun)."""
    if not text or not ctx:
        return []
    hits = []
    toks = []
    for sentence in re.split(r"(?<=[.!?:;])\s+", text):
        for i, m in enumerate(_WORD_RE.finditer(sentence)):
            w = m.group()
            for x in [w] + re.split(r"['’-]", w):
                if x:
                    toks.append((x, i == 0))
    llm_names = ctx.get("llm_names", set())
    for name in ctx.get("private", ()):
        fname = _fold(name)
        case_sensitive = fname in NOUN_NAMES or name in llm_names
        for x, start in toks:
            if _fold(x) != fname:
                continue
            if case_sensitive:
                if not x[:1].isupper() or (start and fname in NOUN_NAMES):
                    continue
            hits.append(name)
            break
    sks = ctx.get("he_skeletons") or ()
    if sks:
        for x, _ in toks:
            if not x[:1].isupper():
                continue
            for ch in ("S", "H"):
                s = skeleton(x, ch)
                if len(s) >= 3 and any(s == k or (len(k) >= 4 and wed(k, s) <= 0.5) for k in sks):
                    hits.append(x)
                    break
    return hits


def _expression_hits(text, ctx):
    out = []
    for f in (ctx or {}).get("forbidden_forms", ()):
        if f and match_spans(text, f, False):
            out.append(f)
    return out


def _capitals_outside_start(text):
    """Majuscules hors début de phrase (hors balises et « I ») : simple avertissement."""
    n = 0
    for sentence in re.split(r"(?<=[.!?:;])\s+", re.sub(r"\{C\d\}|\{P\d\}", "", text or "")):
        for i, m in enumerate(_WORD_RE.finditer(sentence)):
            if i > 0 and m.group()[:1].isupper() and m.group() not in ("I", "TV"):
                n += 1
    return n


# ---------------------------------------------------------------- contexte (entrées du LLM)


def _base_label(label):
    l = _fold(label)
    l = re.sub(r"[\d_\-\s]+$", "", l).strip()
    table = {"couplet": "verse", "refrain": "chorus", "pont": "bridge", "pre-chorus": "verse", "prechorus": "verse",
             "pre chorus": "verse", "hook": "chorus", "interlude": "instrumental", "solo": "instrumental",
             "break": "instrumental", "end": "outro", "ending": "outro", "fin": "outro", "start": "intro"}
    l = table.get(l, l)
    return l if l in SECTION_LABELS else "verse"


def _verses(text):
    """Vers du contrat (lyricsync.verses), avec un repli local si la fonction change de nom (autre chantier)."""
    try:
        from .lyricsync import verses
        return [t for _, t in verses(text)]
    except Exception:
        out = []
        for line in re.sub(r"\r\n?", "\n", text or "").split("\n"):
            s = line.strip()
            if s and not re.match(r"^\s*\[[^\]]+\]\s*$", line):
                out.append(s)
        return out


def _first_lines(text, n=60):
    lines = [l.rstrip() for l in re.sub(r"\r\n?", "\n", text or "").split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines[:n])


def _sections_line(timeline, segments, fps=FPS_OUT):
    secs = []
    for s in (timeline or {}).get("sections") or ():
        try:
            secs.append((_base_label(s.get("label")), float(s["e"]) - float(s["s"])))
        except Exception:
            continue
    if not secs and segments:
        groups = {}
        for sg in segments:
            g = groups.setdefault(sg.get("section", 0), [_base_label(sg.get("label")), 0])
            g[1] += (sg["f1"] - sg["f0"]) / fps
        secs = [tuple(v) for _, v in sorted(groups.items())]
    return ", ".join(f"{l} {round(d)} s" for l, d in secs) if secs else "(unknown)"


def context(p, timeline=None, song_meta=None, segments=None):
    """Textes d'entrée du storyboard, priorités (3.5), langue (2.4), noms privés et graphies interdites.

    p : paramètres du job clip (1.2). song_meta (facultatif) : {"caption", "lyrics_transcribed" (import, déjà
    filtré par la publication de 2.1), "language" (langue votée par Whisper pour un import), "translation"}."""
    p, sm, tl = p or {}, song_meta or {}, timeline or {}
    audio = p.get("audio") or {}
    source = p.get("source") or ("import" if audio.get("kind") == "url" else "generee")
    lsrc = p.get("lyricsSource") or ""
    if source == "import":
        voted = sm.get("language") if sm.get("language") in LANGUAGES else None
        chosen = p.get("language") if lsrc == "perso" and p.get("language") in LANGUAGES else None
        language, mix = chosen or voted or "fr", ""
    else:
        language, mix = language_of(p), mix_of(p)
    lyrics = (p.get("lyrics") or "").strip()
    transcript = (sm.get("lyrics_transcribed") or "").strip()
    if lyrics and lsrc != "reconnues":
        kind = "known"
    elif lyrics or transcript:
        kind, lyrics = "transcribed", lyrics or transcript
    else:
        kind = "none"
    translation = (p.get("translation") or sm.get("translation") or "").strip()
    request = _clean(p.get("description"))
    song_desc = _clean(p.get("songDescription"))
    title = _clean(sm.get("title") or p.get("title"))
    title_raw = title
    if source == "import":
        title = import_title(title)

    forbidden = set()
    request_a, f1 = annotate_expressions(request, language, mix)
    song_desc_a, f2 = annotate_expressions(song_desc, language, mix)
    forbidden |= f1 | f2

    # Paroles pour la bible et vers chantés par plan.
    he_lyrics = text_script(lyrics) == "hebrew" if lyrics else False
    verse_texts, header, block = [], "LYRICS", "(none)"
    if kind == "known":
        if (language == "he" or he_lyrics) and translation:
            header, block = "LYRICS (French translation)", _first_lines(translation)
            tv, lv = _verses(translation), _verses(lyrics)
            verse_texts = tv if len(tv) == len(lv) else []
        else:
            ann, f3 = annotate_expressions(lyrics, language, mix)
            forbidden |= f3
            block = _first_lines(ann)
            verse_texts = _verses(ann)
            if language == "he" or he_lyrics:
                header = f"LYRICS ({HEBREW_NOTE})"
    elif kind == "transcribed":
        ann, f3 = annotate_expressions(lyrics, language, mix)
        forbidden |= f3
        block = _first_lines(ann)
        note = "automatic transcription, may contain mistakes: use it only for the mood and the themes"
        if language == "he" or he_lyrics:
            note += f"; {HEBREW_NOTE}"
        header = f"LYRICS ({note})"

    caption = _cut(p.get("caption") or sm.get("caption") or "", 300)
    style_key = p.get("style") or ""
    extra = [MUSIC_EN[style_key]] if style_key in MUSIC_EN else []
    if p.get("voice") in VOICE_EN:
        extra.append(f"sung by {VOICE_EN[p['voice']]}")
    music = " — ".join(x for x in (caption, ", ".join(extra)) if x) or "(unknown)"

    visual = p.get("visualStyle") if p.get("visualStyle") in STYLES else DEFAULT_STYLE
    if p.get("visualStyle") and p.get("visualStyle") not in STYLES:
        log(f"Storyboard : style visuel inconnu {str(p.get('visualStyle'))[:40]!r}, style {DEFAULT_STYLE!r} utilisé")
    fmt = p.get("format") if p.get("format") in FORMATS else "16:9"
    texts = [request, song_desc, lyrics, title_raw, translation]
    ctx = {
        "id": p.get("id"), "source": source, "language": language, "mix": mix, "lyrics_source": kind,
        "request": request_a, "song_description": song_desc_a, "has_request": bool(request or song_desc),
        "request_hebrew": text_script(request) == "hebrew" if request else False,
        "song_hebrew": text_script(song_desc) == "hebrew" if song_desc else False,
        "title": title, "title_ok": source != "import" and bool(title), "music": music, "music_style": style_key,
        "lyrics_header": header, "lyrics_block": block, "verse_texts": verse_texts,
        "visual_style": visual, "format": fmt, "sections_line": _sections_line(tl, segments),
        "contemplative": source == "import" and kind == "none" and not (request or song_desc),
        "forbidden_forms": forbidden,
        "private": private_names(*texts),
        "llm_names": set(),
        "he_skeletons": _hebrew_skeletons(request, song_desc, title_raw,
                                          *([] if language == "he" else [lyrics]), exclude=forbidden),
        "items": [], "places_seen": [], "stats": new_stats(),
    }
    return ctx


# ---------------------------------------------------------------- éléments de la demande (3.3.7)

_STOP = {"a", "an", "the", "of", "with", "and", "in", "on", "at", "for", "her", "his", "their", "some", "my", "our",
         "your", "little", "small", "big", "large", "old", "young", "together", "two", "three", "four", "few", "many",
         "beautiful", "lovely", "nice", "happy", "very", "by", "from", "to", "who", "that", "its", "she", "he", "they"}
_IRREG = {"children": "child", "women": "woman", "men": "man", "people": "person", "leaves": "leaf",
          "wolves": "wolf", "knives": "knife", "feet": "foot", "teeth": "tooth", "geese": "goose", "mice": "mouse"}
_SYN = {"kid": "child", "mom": "mother", "mum": "mother", "mommy": "mother", "mama": "mother", "grandma": "grandmother",
        "granny": "grandmother", "nana": "grandmother", "grandpa": "grandfather", "granddad": "grandfather",
        "dad": "father", "daddy": "father", "papa": "father", "puppy": "dog", "doggy": "dog", "kitten": "cat",
        "kitty": "cat", "ocean": "sea", "seaside": "sea", "shore": "beach", "blossom": "flower", "bloom": "flower",
        "grandchild": "grandson", "granddaughter": "grandson", "lad": "boy", "lass": "girl", "lady": "woman",
        "gentleman": "man", "sunset": "sunset", "dusk": "sunset", "kitchen": "kitchen", "home": "house"}


def _lemma(w):
    w = _fold(w).strip("'")
    if w in _IRREG:
        return _IRREG[w]
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith(("ches", "shes", "sses", "xes")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    return _SYN.get(w, w)


def _lemmas(text):
    return [_lemma(w) for w in re.findall(r"[a-zA-Zà-ÿ']+", text or "") if _fold(w) not in _STOP and len(w) > 1]


def _item_covered(item, bag):
    ls = _lemmas(item)
    if not ls:
        return True
    return ls[-1] in bag or sum(l in bag for l in ls) / len(ls) >= 0.6


def request_items(llm, ctx):
    """Éléments visuels concrets de la demande (un appel à température 0), sans prénom. [] sans description."""
    req = ctx["request"] or ctx["song_description"]
    if not req:
        return []
    call = _caller(llm, ctx)
    text = call("items", SYSTEM_ITEMS, f"REQUEST: «{req}»", TEMPERATURE["items"], MAX_TOKENS["items"])
    obj = parse_json(text)
    raw = obj.get("items") if isinstance(obj, dict) else (obj if isinstance(obj, list) else None)
    if not isinstance(raw, list):
        _warn(ctx, "items_unparsed")
        return []
    items = []
    for it in raw[:10]:
        it = _clean(it if isinstance(it, str) else "")[:80]
        for n in _name_hits(it, ctx) + _expression_hits(it, ctx):
            it = re.sub(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", " ", it, flags=re.I)
        it = re.sub(r"\s+", " ", it).strip(" ,.;:'-")
        if it and _lemmas(it):
            items.append(it)
    ctx["items"] = items
    return items


# ---------------------------------------------------------------- bible (3.2.1, 3.3.1)


def bible_user(ctx):
    """Message utilisateur de l'appel « bible » (3.3.1)."""
    req = ctx["request"] or "(none)"
    if ctx.get("request_hebrew"):
        req += " (written in Hebrew)"
    lines = [f"VIDEO REQUEST: «{req}»"]
    if ctx.get("items"):
        lines.append("REQUEST ITEMS: " + "; ".join(ctx["items"]))
    lines.append(f"SONG TITLE: «{ctx['title'] if ctx.get('title_ok') else '(none)'}»")
    sd = ctx["song_description"] or "(unknown)"
    if ctx.get("song_hebrew"):
        sd += " (written in Hebrew)"
    lines.append(f"SONG WRITTEN FOR: «{sd}»")
    lines.append(f"MUSIC: {ctx['music']}")
    lines.append(f"{ctx['lyrics_header']}:\n{ctx['lyrics_block']}")
    st = STYLES[ctx["visual_style"]]
    lines.append(f"VISUAL STYLE: {st['name']} — {st['HINT']}")
    lines.append("FORMAT: " + ("vertical 9:16 for phones: favour one or two characters, medium and close framing"
                               if ctx["format"] == "9:16" else "horizontal 16:9: wide landscapes welcome"))
    lines.append(f"SECTIONS: {ctx['sections_line']}")
    if ctx.get("contemplative"):
        lines.append(CONTEMPLATIVE_NOTE)
    return "\n".join(lines)


def _rewrite_drinks(text):
    return DRINKS.sub("sparkling drink", text or "")


def _as_list(v):
    """Valeur du LLM à parcourir : la liste elle-même, [v] pour un objet ou un texte, [] pour le reste (nombre,
    booléen, null). Un JSON valide mais mal typé ne doit jamais faire échouer le storyboard."""
    if isinstance(v, list):
        return v
    if isinstance(v, (dict, str)):
        return [v]
    return []


def _norm_id(x, prefix, n):
    m = re.search(r"(\d)", str(x or ""))
    k = int(m.group(1)) if m else None
    return f"{prefix}{k}" if k and 1 <= k <= n else None


def _normalize_bible(obj, ctx):
    """Bible lisible -> bible au schéma 3.2.1 (types, longueurs, identifiants, valeurs par défaut).
    None si inutilisable."""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        obj = obj[0]
    if not isinstance(obj, dict):
        return None
    b = {}
    b["names"] = [_clean(x)[:40] for x in _as_list(obj.get("names")) if isinstance(x, str) and _clean(x)][:12]
    b["logline"] = _cut(obj.get("logline") if isinstance(obj.get("logline"), str) else "", 200)
    mood = obj.get("mood")
    b["mood"] = _cut(mood if isinstance(mood, str) else "", 60).rstrip(".") or \
        MOOD_BY_MUSIC.get(ctx.get("music_style") if ctx else "", DEFAULT_MOOD)
    light = obj.get("light")
    b["light"] = _cut(_rewrite_drinks(light) if isinstance(light, str) else "", 160) or DEFAULT_LIGHT
    pal = [_clean(x)[:30] for x in _as_list(obj.get("palette")) if isinstance(x, str) and _clean(x)][:4]
    b["palette"] = pal + [c for c in DEFAULT_PALETTE if c not in pal][:max(0, 2 - len(pal))]
    chars, used = [], set()
    for i, c in enumerate(x for x in _as_list(obj.get("characters")) if isinstance(x, dict)):
        cid = _norm_id(c.get("id"), "C", 3)
        if not cid or cid in used:
            cid = next((f"C{k}" for k in (1, 2, 3) if f"C{k}" not in used), None)
        if not cid:
            break
        used.add(cid)
        chars.append({"id": cid, "role": _cut(c.get("role") if isinstance(c.get("role"), str) else "", 40).rstrip("."),
                      "look": _cut(_rewrite_drinks(c.get("look")) if isinstance(c.get("look"), str) else "", 220)})
    places, used = [], set()
    for c in (x for x in _as_list(obj.get("places")) if isinstance(x, dict)):
        pid = _norm_id(c.get("id"), "P", 3)
        if not pid or pid in used:
            pid = next((f"P{k}" for k in (1, 2, 3) if f"P{k}" not in used), None)
        if not pid:
            break
        used.add(pid)
        places.append({"id": pid, "look": _cut(_rewrite_drinks(c.get("look")) if isinstance(c.get("look"), str)
                                               else "", 220)})
    chars.sort(key=lambda c: c["id"])
    places.sort(key=lambda c: c["id"])
    if ctx and ctx.get("contemplative"):
        chars = []
    b["characters"], b["places"] = chars, places
    motif = obj.get("motif")
    b["motif"] = _cut(_rewrite_drinks(motif) if isinstance(motif, str) else "", 60).rstrip(".")
    ids = {c["id"] for c in chars} | {p["id"] for p in places}
    ms = []
    for m in (x for x in _as_list(obj.get("must_show")) if isinstance(x, (dict, str))):
        if isinstance(m, str):
            m = {"what": m, "ids": []}
        what = _cut(m.get("what") if isinstance(m.get("what"), str) else "", 120).rstrip(".")
        mids = [str(i).strip("{} ").upper() for i in _as_list(m.get("ids")) if isinstance(i, str)]
        if what:
            ms.append({"what": what, "ids": [i for i in dict.fromkeys(mids) if i in ids]})
    b["must_show"] = ms[:5]
    arc = obj.get("arc") if isinstance(obj.get("arc"), dict) else {}
    b["arc"] = {k: (_cut(arc.get(k), 200) if isinstance(arc.get(k), str) and arc.get(k).strip(" .") else
                    DEFAULT_INTENTS[k]) for k in ("intro", "verse", "chorus", "bridge", "outro")}
    return b


def _ages(text):
    out = []
    for m in AGE.finditer(text or ""):
        w = (m.group(1) or m.group(2) or "").lower()
        if w.isdigit():
            out.append(int(w))
        elif w in NUM_WORDS:
            out.append(NUM_WORDS[w])
    return out


def is_child(char):
    """Personnage enfant : rôle ou look avec child, boy, girl, baby, toddler, teen..., ou un âge de moins de 18 ans."""
    t = f"{char.get('role', '')} {char.get('look', '')}"
    return bool(CHILD_WORDS.search(t)) or any(a < 18 for a in _ages(t))


def _text_problems(where, text, ctx, person=False, sentence=False):
    """Problèmes de contenu communs (anglais, prénoms, expressions, mots interdits, texte écrit, chant)."""
    ps = []
    if not _is_english(text, sentence):
        ps.append(f"{where}: write it in English")
    if _name_hits(text, ctx):
        ps.append(f"{where}: never use a first name; describe the person by their role")
    for f in _expression_hits(text, ctx):
        ps.append(f"{where}: never write the foreign expression «{f}»; show its meaning instead")
    bad = _find_words(text, FORBIDDEN)
    if bad:
        ps.append(f"{where}: remove «{bad[0]}» (gentle, family-friendly video)")
    txt = _find_words(text, TEXT_OBJECTS)
    if txt:
        ps.append(f"{where}: no written words, signs or screens: remove «{txt[0]}»")
    if SINGING.search(text):
        ps.append(f"{where}: nobody sings or speaks to the camera; show the scene instead")
    if person and ORIGIN.search(text):
        ps.append(f"{where}: never describe a person's origin, religion or ethnic features")
    elif SKIN.search(text):
        ps.append(f"{where}: never describe a person's ethnic features")
    return ps


def validate_bible(b, ctx, items=()):
    """Problèmes de la bible (liste vide = valide), en anglais, pour le message de réparation (3.3.6)."""
    if not isinstance(b, dict):
        return ["the answer is not a valid JSON object with the keys logline, mood, light, palette, characters, "
                "places, motif, must_show, arc, names"]
    ps = []
    if not b.get("places"):
        ps.append("places: at least one place is required")
    for c in b.get("characters", []):
        w = f"character {c['id']}"
        if not c["role"]:
            ps.append(f"{w}: the role is missing (for example \"the grandmother\")")
        n = _wc(c["look"])
        if n < 8:
            ps.append(f"{w}: the look must be one line of 12 to 30 words (apparent age, build, hair, everyday outfit "
                      f"with its colours, one accessory)")
        else:
            ps += _text_problems(w, f"{c['role']}: {c['look']}", ctx, person=not _is_animal(c))
    for pl in b.get("places", []):
        w = f"place {pl['id']}"
        if _wc(pl["look"]) < 8:
            ps.append(f"{w}: the look must be one line of 12 to 30 words (what it is, three visual elements, "
                      f"the time of day)")
        else:
            ps += _text_problems(w, pl["look"], ctx)
    for key in ("logline", "light", "motif"):
        if b.get(key) and _wc(b[key]) >= 2:
            ps += _text_problems(key, b[key], ctx)
    for i, m in enumerate(b.get("must_show", [])):
        ps += _text_problems(f"must_show {i + 1}", m["what"] if _wc(m["what"]) > 2 else f"the {m['what']}", ctx)
    if items:
        bag = set(_lemmas(" ".join([c["role"] + " " + c["look"] for c in b.get("characters", [])]
                                   + [p["look"] for p in b.get("places", [])]
                                   + [b.get("motif", ""), b.get("light", "")]
                                   + [m["what"] for m in b.get("must_show", [])])))
        for it in items:
            if not _item_covered(it, bag):
                ps.append(f"the request mentions «{it}»: add it to the bible (character, place or motif) and to "
                          f"must_show")
    return ps


def _generic_look(role):
    r = _fold(role)
    if re.search(r"\b(dog|puppy)\b", r):
        return "a small friendly dog with soft golden fur, floppy ears, bright eyes and a red collar"
    if re.search(r"\b(cat|kitten)\b", r):
        return "a fluffy grey and white cat with green eyes, a long tail and a small blue collar"
    if re.search(r"grandmother|grandma|granny|old woman|elderly woman", r):
        return "a woman in her seventies, short grey hair, a soft blue cardigan over a white blouse, a beige skirt, " \
               "round glasses"
    if re.search(r"grandfather|grandpa|old man|elderly man", r):
        return "a man in his seventies, short white hair, a green knitted pullover over a checked shirt, brown " \
               "trousers, a flat cap"
    if re.search(r"\bgirl\b|daughter", r):
        return "a girl of about seven, long brown hair in a ponytail, a yellow T-shirt, blue denim overalls, white " \
               "sneakers, a small backpack"
    if re.search(r"\bboy\b|\bson\b", r):
        return "a boy of about seven, short brown hair, a red and white striped T-shirt, blue shorts, white " \
               "sneakers, a small cap"
    if re.search(r"\b(child|kid|baby|toddler)\b", r):
        return "a child of about five, short curly hair, a green T-shirt, blue trousers, yellow rubber boots, a " \
               "small teddy bear"
    if re.search(r"woman|mother|mom|mum|wife|bride|sister|aunt|lady", r):
        return "a woman in her forties, shoulder-length brown hair, a light blue dress with a white cardigan, flat " \
               "shoes, a thin silver necklace"
    if re.search(r"\bman\b|father|dad|husband|groom|brother|uncle", r):
        return "a man in his forties, short dark hair, a white shirt with rolled sleeves, navy trousers, brown " \
               "shoes, a wristwatch"
    return "a person in their forties, short brown hair, a soft green sweater, beige trousers, white sneakers, a " \
           "canvas bag"


def fallback_bible(ctx=None):
    """Bible de secours, toujours valide : aucun personnage, trois lieux paisibles, ambiance du style musical."""
    mood = MOOD_BY_MUSIC.get((ctx or {}).get("music_style") or "", DEFAULT_MOOD)
    return {"names": [], "logline": "A gentle journey through peaceful places, from morning light to sunset.",
            "mood": mood, "light": DEFAULT_LIGHT, "palette": list(DEFAULT_PALETTE), "characters": [],
            "places": [{"id": f"P{i + 1}", "look": look} for i, look in enumerate(FALLBACK_PLACES)],
            "motif": "a drifting paper lantern", "must_show": [], "arc": _default_arc(), "fallback": True}


def _default_arc():
    return {k: DEFAULT_INTENTS[k] for k in ("intro", "verse", "chorus", "bridge", "outro")}


def _salvage_bible(b, ctx):
    """Bible encore fautive après deux réparations : personnages fautifs retirés, lieux fautifs remplacés,
    champs généraux remis par défaut. La couverture de la demande devient un simple avertissement."""
    b = json.loads(json.dumps(b))
    keep = []
    for c in b["characters"]:
        if c["role"] and _wc(c["look"]) >= 8 and not _text_problems("c", f"{c['role']}: {c['look']}", ctx,
                                                                    not _is_animal(c)):
            keep.append(c)
        else:
            _warn(ctx, "bible_character_dropped")
    b["characters"] = keep
    places = []
    for i, pl in enumerate(b["places"]):
        if _wc(pl["look"]) < 8 or _text_problems("p", pl["look"], ctx):
            _warn(ctx, "bible_place_replaced")
            pl = {"id": pl["id"], "look": FALLBACK_PLACES[i % len(FALLBACK_PLACES)]}
        places.append(pl)
    if not places:
        places = [{"id": "P1", "look": FALLBACK_PLACES[0]}]
    b["places"] = places
    for key, default in (("light", DEFAULT_LIGHT), ("logline", ""), ("motif", "")):
        if b.get(key) and _wc(b[key]) >= 2 and _text_problems(key, b[key], ctx):
            b[key] = default
    ids = {c["id"] for c in b["characters"]} | {p["id"] for p in b["places"]}
    b["must_show"] = [m for m in b["must_show"] if not _text_problems("m", m["what"] if _wc(m["what"]) > 2
                                                                      else f"the {m['what']}", ctx)]
    for m in b["must_show"]:
        m["ids"] = [i for i in m["ids"] if i in ids]
    b["salvaged"] = True
    return b


def _converse(call, kind, system, user, temperature, max_new_tokens, step, ctx, repairs=2):
    """Un appel puis jusqu'à `repairs` réparations. step(obj, attempt) -> problèmes restants (liste)."""
    history, problems = [], []
    for attempt in range(repairs + 1):
        if attempt == 0:
            text = call(kind, system, user, temperature, max_new_tokens)
        else:
            ctx["stats"]["repairs"] += 1
            text = call(f"{kind}_repair", system, user, TEMPERATURE["repair"], max_new_tokens, history)
        obj = parse_json(text)
        problems = step(obj, attempt)
        if attempt == 0:
            ctx["stats"]["asked"] += 1
            ctx["stats"]["json_first"] += obj is not None
            ctx["stats"]["valid_first"] += not problems
        if not problems:
            return attempt, []
        if not (text or "").strip() and attempt >= 1:
            break  # LLM muet : inutile d'insister
        history = history + [(text, repair_message(problems))]
    return repairs, problems


def write_bible(llm, ctx):
    """Bible validée (1 appel + 2 réparations au plus), sinon bible récupérée, sinon bible de secours."""
    call = _caller(llm, ctx)
    items = ctx.get("items") or []
    state = {"best": None, "best_n": None}

    def step(obj, attempt):
        b = _normalize_bible(obj, ctx)
        local = ctx
        if b is not None and b["names"]:
            local = dict(ctx, private=set(ctx["private"]) | private_names(llm_names=b["names"]),
                         llm_names=set(ctx["llm_names"]) | {x for n in b["names"] for x in n.split()})
        ps = validate_bible(b, local, items)
        if b is not None and (state["best"] is None or len(ps) <= state["best_n"]):
            state["best"], state["best_n"] = b, len(ps)
        return ps

    _, problems = _converse(call, "bible", SYSTEM_BIBLE, bible_user(ctx), TEMPERATURE["bible"], MAX_TOKENS["bible"],
                            step, ctx)
    b = state["best"]
    if b is None:
        _warn(ctx, "bible_fallback")
        ctx["stats"]["bible"] = "fallback"
        b = fallback_bible(ctx)
    elif problems:
        hard = [p for p in problems if not p.startswith("the request mentions")]
        if len(hard) != len(problems):
            _warn(ctx, "request_items_missing")
        b = _salvage_bible(b, ctx) if hard else b
        ctx["stats"]["bible"] = "salvaged" if hard else "ok"
    else:
        ctx["stats"]["bible"] = "ok"
    if items:
        bag = set(_lemmas(json.dumps({k: b.get(k) for k in ("characters", "places", "motif", "light", "must_show")},
                                     ensure_ascii=False)))
        ctx["stats"]["items_missing"] = sum(1 for it in items if not _item_covered(it, bag))
    ctx["llm_names"] = {x for n in b.get("names", []) for x in re.split(r"\s+", n) if x}
    ctx["private"] = set(ctx["private"]) | private_names(llm_names=b.get("names", []))
    return b


# ---------------------------------------------------------------- plans d'une section (3.2.2, 3.3.2)


def _bible_compact(bible):
    keep = {k: bible[k] for k in ("logline", "mood", "light", "palette", "characters", "places", "motif",
                                  "must_show") if k in bible}
    return json.dumps(keep, ensure_ascii=False, separators=(",", ":"))


def _role_phrase(char):
    """Rôle avec article défini : « a grandmother » -> « the grandmother »."""
    r = _clean(char.get("role")).rstrip(".") or "the person"
    r = re.sub(r"^(a|an|my|our|her|his|their|your)\s+", "", r, flags=re.I)
    if not re.match(r"^the\s", r, re.I):
        r = "the " + r
    return _decap(r)


def _tagify(text, bible):
    """Balises normalisées ({c1}, [C1], C1 -> {C1}) ; rôle d'un personnage écrit en clair -> sa balise."""
    t = _clean(text)
    t = re.sub(r"[{\[]\s*([cCpP])\s*(\d)\s*[}\]]", lambda m: "{" + m.group(1).upper() + m.group(2) + "}", t)
    t = re.sub(r"(?<![\w{])([CP][1-3])(?![\w}])", r"{\1}", t)
    for c in bible.get("characters", []):
        tag = "{" + c["id"] + "}"
        if tag in t:
            continue
        role = re.sub(r"^the\s+", "", _role_phrase(c), flags=re.I)
        if len(role) >= 3:
            t, n = re.subn(r"\b(?:the|a|an)\s+" + re.escape(role) + r"\b", tag, t, count=1, flags=re.I)
    return t


def _child_in(chars, bible):
    by = {c["id"]: c for c in bible.get("characters", [])}
    return any(is_child(by[c]) for c in chars if c in by)


def _normalize_shot(raw, slot, bible):
    """Plan brut du LLM -> plan au schéma 3.2.2, avec les corrections sûres faites par Python."""
    raw = raw if isinstance(raw, dict) else {}
    cids = [c["id"] for c in bible.get("characters", [])]
    pids = [p["id"] for p in bible.get("places", [])]
    image = _tagify(raw.get("image") or raw.get("first_frame") or raw.get("frame") or "", bible)
    motion = _tagify(raw.get("motion") or raw.get("action") or raw.get("movement") or "", bible)
    listed = raw.get("chars") or raw.get("characters") or []
    if isinstance(listed, str):
        listed = re.findall(r"C\d", listed.upper())
    chars = []
    for c in _as_list(listed) + re.findall(r"\{(C\d)\}", image + " " + motion):
        c = str(c).strip("{} ").upper()
        if c in cids and c not in chars:
            chars.append(c)
    place = str(raw.get("place") or "").strip("{} ").upper()
    m = re.search(r"P(\d)", place)
    place = f"P{m.group(1)}" if m else place
    if place not in pids:
        in_text = [p for p in re.findall(r"\{(P\d)\}", image) if p in pids]
        place = in_text[0] if in_text else (pids[0] if len(pids) == 1 else (slot.get("place") or ""))
    size = _fold(raw.get("size")).replace("_", " ").strip()
    size = size if size in SIZES else SIZE_SYN.get(size, slot.get("size") if slot.get("size") in SIZES else "medium")
    cam = _fold(raw.get("camera")).replace("-", " ").strip()
    cam = cam.replace(" ", "_") if cam.replace(" ", "_") in CAMERAS else CAMERA_SYN.get(cam, "static")
    role = _fold(raw.get("role")).strip()
    role = role if role in ROLES else ROLE_SYN.get(role, "story")
    child = _child_in(chars, bible)
    if not child:
        image, motion = _rewrite_drinks(image), _rewrite_drinks(motion)
    return {"n": slot["n"], "chars": chars, "place": place, "size": size, "camera": cam, "role": role,
            "image": _cut(image, 260), "motion": _cut(motion, 180), "fallback": False}


def _shot_problems(shot, bible, ctx, seen_places=()):
    """Problèmes d'un plan normalisé (3.3.6, points 2 et 3)."""
    w = f"shot {shot['n']}"
    ps = []
    cids = [c["id"] for c in bible.get("characters", [])]
    pids = [p["id"] for p in bible.get("places", [])]
    for tag in re.findall(r"\{([^}]*)\}", shot["image"] + " " + shot["motion"]):
        if tag not in cids and tag not in pids:
            ps.append(f"{w}: the tag {{{tag}}} does not exist (use only " + ", ".join("{" + c + "}" for c in cids)
                      + ")" if cids else f"{w}: there is no character in this video; show the place only")
    if len(shot["chars"]) > 2:
        ps.append(f"{w}: at most 2 characters per shot")
    if shot["place"] not in pids:
        ps.append(f"{w}: place \"{shot['place'] or '?'}\" does not exist (use " + " or ".join(pids) + ")")
    for c in shot["chars"]:
        if "{" + c + "}" not in shot["image"]:
            ps.append(f"{w}: name {c} in \"image\" with its tag {{{c}}}")
    if _wc(shot["image"]) < 6:
        ps.append(f"{w}: \"image\" is missing or too short (10 to 35 words)")
    if _wc(shot["motion"]) < 3:
        ps.append(f"{w}: \"motion\" is missing or too short (6 to 25 words)")
    both = f"{shot['image']} {shot['motion']}"
    for field in ("image", "motion"):
        if shot[field] and _wc(shot[field]) >= 3:
            ps += _text_problems(f"{w}: \"{field}\"", shot[field], ctx, sentence=field == "image")
    if BIG_ACTIONS.search(both):
        ps.append(f"{w}: one simple, gentle action only (no running, jumping, fighting or crowd)")
    child = _child_in(shot["chars"], bible)
    if child and DRINKS.search(both):
        ps.append(f"{w}: no alcohol or glasses for a toast in a shot with a child")
    if child and CHILD_UNSAFE.search(both):
        ps.append(f"{w}: a child is never shown in a bath, a bathroom or a bedroom")
    if shot["size"] in ("close", "detail") and shot["chars"] and PRECISE_HANDS.search(both):
        ps.append(f"{w}: hands doing precise work (instruments, writing, knitting) only in wide or medium shots")
    if ctx is not None and ctx.get("has_request") and shot["place"] in pids:
        k = pids.index(shot["place"])
        missing = [p for p in pids[:k] if p not in seen_places]
        if missing:
            ps.append(f"{w}: the video must show {missing[0]} before {shot['place']} {SOFT}")
    return ps


def validate_shots(shots, slots, bible, ctx=None):
    """Problèmes des plans d'une section (liste vide = valide)."""
    ps = []
    want = [s["n"] for s in slots]
    got = [s["n"] for s in shots]
    for n in want:
        if n not in got:
            ps.append(f"shot {n}: missing")
    for n in got:
        if n not in want:
            ps.append(f"shot {n}: not requested (write only shots " + ", ".join(map(str, want)) + ")")
    seen = list((ctx or {}).get("places_seen", []))
    for s in shots:
        ps += _shot_problems(s, bible, ctx, seen)
        if s["place"] not in seen:
            seen.append(s["place"])
    return ps


# Élément qui bouge dans un plan de secours : (mots du lieu, image, mouvement, caméra)
_MOVERS = [
    (r"\b(sea|ocean|beach|wave|waves|lake|river|pond|fountain|water|stream|harbou?r|port|seaside|coast|bay)\b",
     "the water rippling and sparkling in the light", "Small waves ripple and sparkle on the water.", "static"),
    (r"\b(candles?|lanterns?|fireplace|fire|menorah|hanukkiah|campfire|torch)\b",
     "the soft candle flames glowing", "The candle flames flicker softly.", "static"),
    (r"\b(kitchen|living room|room|interior|inside|house|home|caf[eé]|restaurant|hall|table|window|apartment)\b",
     "light curtains moving in a soft breeze from an open window",
     "The light curtains sway softly in a gentle breeze.", "static"),
    (r"\b(garden|tree|trees|forest|woods|leaves|park|orchard|vine|vines|meadow|grass|field|flowers?|roses?|"
     r"hedge|vineyard)\b",
     "leaves and flowers swaying in a light breeze", "Leaves and flowers sway gently in a light breeze.", "pan"),
    (r".", "clouds drifting slowly across the sky", "Clouds drift slowly across the sky.", "pan"),
]


def _mover(look):
    for rx, img, mot, cam in _MOVERS:
        if re.search(rx, look or "", re.I):
            return img, mot, cam
    return _MOVERS[-1][1:]


def fallback_shot(slot, bible):
    """Plan de secours déterministe, toujours valide (3.3.6, point 6) : le lieu vide, avec un élément qui bouge
    (eau, flammes, rideaux, feuillage, nuages), caméra fixe ou panoramique lent. Jamais un zoom sur image fixe."""
    places = bible.get("places") or [{"id": "P1", "look": FALLBACK_PLACES[0]}]
    pid = slot.get("place") if slot.get("place") in [p["id"] for p in places] else places[0]["id"]
    look = next(p["look"] for p in places if p["id"] == pid).rstrip(".")
    img, mot, cam = _mover(look)
    if cam == "pan":
        cam = "pan_left" if int(slot.get("n", 0)) % 2 else "pan_right"
    return {"n": slot["n"], "chars": [], "place": pid, "size": "wide", "camera": cam, "role": "establishing",
            "image": _cut(f"The place is empty and quiet, with {img}.", 260),
            "motion": _cut(mot, 180), "fallback": True}


def _ordinal(k):
    return ORDINALS.get(k, f"{k}th")


def section_user(bible, section, slots, shown_before=(), prev_shot=None, must=()):
    """Message utilisateur d'une section (3.3.2)."""
    label = section.get("label", "verse")
    occ = int(section.get("occurrence") or 1)
    intent = (bible.get("arc") or {}).get(label if label in DEFAULT_INTENTS else "verse") \
        or DEFAULT_INTENTS.get(label, DEFAULT_INTENTS["verse"])
    if label == "instrumental":
        intent = DEFAULT_INTENTS["instrumental"]
    head = label if occ == 1 else f"{label}, {_ordinal(occ)} time"
    lines = [f"BIBLE: {_bible_compact(bible)}",
             f"SECTION: {head} — intent: {intent} — energy: {section.get('energy', 'medium')}"]
    cids = [c["id"] for c in bible.get("characters", [])]
    pids = [p["id"] for p in bible.get("places", [])]
    lines.append("IDS: characters " + (", ".join(cids) if cids else "none (no character in this video)")
                 + "; places " + ", ".join(pids))
    if shown_before:
        lines.append("SHOWN IN THIS SECTION THE FIRST TIME: " +
                     "; ".join(f"{s['n']}: {s['image']}" for s in shown_before) +
                     " — show what comes next, not the same thing")
    if prev_shot:
        lines.append(f"PREVIOUS SHOT: {prev_shot['n']}: {prev_shot['image']}")
    lines.append("SHOTS TO WRITE:")
    for s in slots:
        sung = s.get("sung")
        what = f"«{sung}»" if sung else ("(singing)" if s.get("singing") else "(instrumental)")
        extra = " | climax" if s.get("climax") else ""
        lines.append(f"{s['n']} | {s['s']:.1f}-{s['e']:.1f} s | {what}{extra}")
    lines.append("SUGGESTED SIZES: " + ", ".join(f"{s['n']} {s.get('size', 'medium')}" for s in slots))
    if must:
        lines.append("MUST SHOW in at least one of these shots: " +
                     "; ".join(f"{m['what']} ({', '.join(m['ids'])})" if m.get("ids") else m["what"] for m in must))
    return "\n".join(lines)


def _shot_list(obj):
    if isinstance(obj, dict):
        for k in ("shots", "Shots", "plans"):
            if isinstance(obj.get(k), list):
                return obj[k]
        if "image" in obj:
            return [obj]
    if isinstance(obj, list):
        return obj
    return None


def write_section(llm, bible, section, slots, shown_before=(), prev_shot=None, ctx=None, must=(), keep=None):
    """Plans d'une section (un appel + deux réparations au plus) ; chaque plan resté invalide est remplacé par le
    plan de secours. `keep` (dictionnaire n -> plan) permet de ne redemander que certains plans (réécriture).
    Renvoie la liste des plans, dans l'ordre des créneaux."""
    ctx = ctx if ctx is not None else {"stats": new_stats(), "places_seen": []}
    call = _caller(llm, ctx)
    good = dict(keep or {})
    soft = {}  # plans dont le seul défaut est l'ordre des lieux
    by_n = {s["n"]: s for s in slots}
    todo = [s for s in slots if s["n"] not in good]
    if not todo:
        return [good[s["n"]] for s in slots]
    user = section_user(bible, section, slots, shown_before, prev_shot, must)

    def step(obj, attempt):
        lst = _shot_list(obj)
        if lst is None:
            return ["the answer is not valid JSON: {\"shots\": [...]} with one entry per shot number"]
        raw_by_n, extra = {}, []
        for i, r in enumerate(x for x in lst if isinstance(x, dict)):
            try:
                n = int(str(r.get("n")).strip())
            except Exception:
                n = slots[i]["n"] if i < len(slots) else None
            if n in by_n and n not in raw_by_n:
                raw_by_n[n] = r
            elif n is not None:
                extra.append(n)
        seen = list(ctx.get("places_seen", []))
        problems = []
        for s in slots:
            if s["n"] in good:
                seen += [good[s["n"]]["place"]] if good[s["n"]]["place"] not in seen else []
                continue
            if s["n"] not in raw_by_n:
                problems.append(f"shot {s['n']}: missing")
                continue
            sh = _normalize_shot(raw_by_n[s["n"]], s, bible)
            ps = _shot_problems(sh, bible, ctx, seen)
            if not ps:
                good[s["n"]] = sh
            elif all(p.endswith(SOFT) for p in ps):
                soft[s["n"]] = sh
            if (not ps or s["n"] in soft) and sh["place"] not in seen:
                seen.append(sh["place"])
            problems += ps
        problems += [f"shot {n}: not requested" for n in extra if n not in by_n]
        return problems if any(s["n"] not in good for s in slots) else []

    _converse(call, "section", SYSTEM_SECTION, user, TEMPERATURE["section"], section_max_tokens(len(slots)),
              step, ctx)
    out = []
    for s in slots:
        if s["n"] in good:
            out.append(good[s["n"]])
        elif s["n"] in soft:
            out.append(soft[s["n"]])
            _warn(ctx, "place_order")
        else:
            ctx["stats"]["fallback_shots"] += 1
            out.append(fallback_shot(s, bible))
    for sh in out:
        if sh["place"] not in ctx.setdefault("places_seen", []):
            ctx["places_seen"].append(sh["place"])
        if _capitals_outside_start(sh["image"]) or _capitals_outside_start(sh["motion"]):
            _warn(ctx, "capitals_in_prompt")
    return out


# ---------------------------------------------------------------- personnes réelles et marques (3.3.4)


def realness_check(llm, lines, default=None, ctx=None):
    """Indices (à partir de 0) des lignes signalées. Réponse illisible : `default` (None -> aucune ligne)."""
    lines = list(lines)
    if not lines:
        return []
    call = _caller(llm, ctx)
    user = "\n".join(f"{i + 1}. {_clean(l)}" for i, l in enumerate(lines))
    text = call("realness", SYSTEM_REALNESS, user, TEMPERATURE["realness"],
                max(MAX_TOKENS["realness"], 40 + 4 * len(lines)))
    obj = parse_json(text)
    raw = obj.get("flagged") if isinstance(obj, dict) else (obj if isinstance(obj, list) else None)
    if not isinstance(raw, list):
        if ctx is not None:
            _warn(ctx, "realness_unparsed")
        return list(default) if default is not None else []
    out = []
    for x in raw:
        try:
            k = int(x) - 1
        except Exception:
            continue
        if 0 <= k < len(lines) and k not in out:
            out.append(k)
    return sorted(out)


def _plain(text, bible):
    """Texte d'un plan lisible par le contrôle : balises remplacées par les rôles."""
    roles = {c["id"]: _role_phrase(c) for c in bible.get("characters", [])}
    return re.sub(r"\{(C\d)\}", lambda m: roles.get(m.group(1), "someone"), re.sub(r"\{P\d\}", "the place", text))


# ---------------------------------------------------------------- découpage en sections à écrire


def _section_energy(tl_sections, s, e, label):
    """Énergie d'une section : champ « energy » ou « rms » de la chronologie (tiers), sinon selon le libellé."""
    best, ov = None, 0.0
    for sec in tl_sections or ():
        try:
            o = min(e, float(sec["e"])) - max(s, float(sec["s"]))
        except Exception:
            continue
        if o > ov:
            best, ov = sec, o
    if best is not None:
        if best.get("energy") in ("low", "medium", "high"):
            return best["energy"]
        rms = [float(x["rms"]) for x in tl_sections if isinstance(x.get("rms"), (int, float))]
        if isinstance(best.get("rms"), (int, float)) and len(rms) >= 3:
            rs = sorted(rms)
            lo, hi = rs[len(rs) // 3], rs[(2 * len(rs)) // 3]
            return "low" if best["rms"] < lo else ("high" if best["rms"] >= hi else "medium")
    return DEFAULT_ENERGY.get(label, "medium")


def section_plan(segments, shots, timeline=None, ctx=None, fps=FPS_OUT):
    """Groupes à écrire : une entrée par section qui contient au moins un plan neuf (premier segment qui l'utilise).
    Chaque groupe : {"key", "label", "occurrence", "s", "e", "energy", "slots": [...], "prev": n du plan
    précédent dans le clip ou None}. Les plans repris (refrains suivants) ne sont pas redemandés."""
    segs = sorted(segments or [], key=lambda g: (g.get("k", 0), g["f0"]))
    for i, g in enumerate(segs):
        g.setdefault("k", i)
    tl = timeline or {}
    tl_lines = tl.get("lines") or []
    verse_texts = (ctx or {}).get("verse_texts") or []
    lyrics_kind = (ctx or {}).get("lyrics_source", "none")
    rot = ROTATION.get((ctx or {}).get("format", "16:9"), ROTATION["16:9"])
    shot_by_n = {s["n"]: s for s in shots or []}
    owner = {}
    for g in segs:
        if g.get("shot") is not None and g["shot"] not in owner:
            owner[g["shot"]] = g
    sec_range = {}
    for g in segs:
        r = sec_range.setdefault(g.get("section", 0), [g["f0"], g["f1"], g])
        r[0], r[1] = min(r[0], g["f0"]), max(r[1], g["f1"])
    occ_of, count = {}, {}
    for sec in sorted(sec_range, key=lambda k: sec_range[k][0]):
        g0 = sec_range[sec][2]
        lab = _base_label(g0.get("label"))
        count[lab] = count.get(lab, 0) + 1
        occ_of[sec] = int(g0.get("occurrence") or count[lab])
    groups = {}
    for n in sorted(owner, key=lambda n: owner[n]["k"]):
        g = owner[n]
        sec = g.get("section", 0)
        f0, f1, g0 = sec_range[sec]
        label = _base_label(g.get("label") or g0.get("label"))
        grp = groups.get(sec)
        if grp is None:
            s, e = f0 / fps, f1 / fps
            prev_seg = next((x for x in reversed(segs) if x["k"] < g["k"]), None)
            grp = groups[sec] = {"key": sec, "label": label, "occurrence": occ_of[sec],
                                 "s": round(s, 2), "e": round(e, 2),
                                 "energy": _section_energy(tl.get("sections"), s, e, label), "slots": [],
                                 "prev": prev_seg.get("shot") if prev_seg else None}
        s0, s1 = g["f0"] / fps, g["f1"] / fps
        idx = g.get("lines")
        if idx is None:
            idx = [l["n"] for l in tl_lines if isinstance(l, dict) and "n" in l and "s" in l and "e" in l
                   and min(s1, float(l["e"])) - max(s0, float(l["s"])) > 0.3]
        sung = " / ".join(verse_texts[i] for i in idx if isinstance(i, int) and 0 <= i < len(verse_texts))
        meta = shot_by_n.get(n, {})
        climax = bool(meta.get("climax") or meta.get("role") == "climax")
        k = len(grp["slots"])
        grp["slots"].append({"n": n, "s": round(s0, 1), "e": round(s1, 1), "sung": _cut(sung, 160) if sung else "",
                             "singing": bool(idx) and lyrics_kind != "none", "climax": climax,
                             "size": "medium" if climax else rot[k % len(rot)]})
    return [groups[k] for k in sorted(groups)]


# ---------------------------------------------------------------- références et prompts (2.5, 2.6, 3.7)


def _pronoun(char):
    t = _fold(f"{char.get('role', '')} {char.get('look', '')}")
    if re.search(r"\b(dog|puppy|cat|kitten|bird|rabbit|horse|pony|animal|parrot|hamster|bear)\b", t):
        return "It"
    if re.search(r"\b(woman|girl|grandmother|grandma|granny|mother|mom|mum|wife|bride|sister|aunt|lady|daughter|"
                 r"her|she)\b", t):
        return "She"
    if re.search(r"\b(man|boy|grandfather|grandpa|father|dad|husband|groom|brother|uncle|son|his|he)\b", t):
        return "He"
    return "The person"


def _is_animal(char):
    return _pronoun(char) == "It"


def ref_specs(bible, style, fmt, seed):
    """Fiches de référence FLUX (2.5) : corps entier puis visage de chaque personnage, plaque vide de chaque lieu.
    Chaque fiche : {"id", "kind", "char"|"place", "w", "h", "seed", "refs", "prompt"}."""
    st = STYLES.get(style, STYLES[DEFAULT_STYLE])
    kw, kh = FORMATS.get(fmt, FORMATS["16:9"])["key"]
    mood = bible.get("mood") or DEFAULT_MOOD
    out = []
    for k, c in enumerate(bible.get("characters", []), 1):
        look = c["look"].rstrip(".")
        if _is_animal(c):
            body = (f"{st['LEAD']} Full-body character reference of {look}. It stands in profile in a relaxed pose, "
                    f"the whole body visible, centred on a plain light grey background, soft even front light, alone "
                    f"in the picture. Style: {st['TAG']} Mood: calm.")
            face = (f"{st['LEAD']} Close portrait of the same animal as in image 1: identical fur, markings and "
                    f"accessories. Looking at the camera, plain light grey background, soft even front light. "
                    f"Style: {st['TAG']} Mood: calm.")
        else:
            body = (f"{st['LEAD']} Full-body character reference of {look}. {_pronoun(c)} stands facing the camera in "
                    f"a relaxed neutral pose, arms by the sides, the whole figure visible from head to feet, centred "
                    f"on a plain light grey background, soft even front light, alone in the picture. "
                    f"Style: {st['TAG']} Mood: calm.")
            face = (f"{st['LEAD']} Head-and-shoulders portrait of the same person as in image 1: identical face, hair, "
                    f"clothes and accessories. Looking at the camera with a gentle smile, plain light grey "
                    f"background, soft even front light. Style: {st['TAG']} Mood: calm.")
        out.append({"id": f"{c['id']}_body", "kind": "character_body", "char": c["id"], "w": BODY_SIZE[0],
                    "h": BODY_SIZE[1], "seed": seed + SEED_REFS + 10 * k + 1, "refs": [], "prompt": body})
        out.append({"id": f"{c['id']}_face", "kind": "character_face", "char": c["id"], "w": FACE_SIZE[0],
                    "h": FACE_SIZE[1], "seed": seed + SEED_REFS + 10 * k + 2, "refs": [f"{c['id']}_body"],
                    "prompt": face})
    for k, p in enumerate(bible.get("places", []), 1):
        prompt = (f"{st['LEAD']} Wide establishing view of an empty, deserted {_decap(p['look'].rstrip('.'))}, quiet "
                  f"and still. {_period(_cap(bible.get('light') or DEFAULT_LIGHT))} {COMPOSITION.get(fmt, '')} "
                  f"Style: {st['TAG']} Mood: {mood}.")
        out.append({"id": p["id"], "kind": "place", "place": p["id"], "w": kw, "h": kh,
                    "seed": seed + SEED_REFS + 100 + k, "refs": [], "prompt": _clean(prompt)})
    return out


def choose_refs(shot, bible):
    """Références d'une image clé, par position (2.6), 3 au plus."""
    cids = [c["id"] for c in bible.get("characters", [])]
    pids = [p["id"] for p in bible.get("places", [])]
    chars = [c for c in shot.get("chars", []) if c in cids][:2]
    place = shot.get("place") if shot.get("place") in pids else None
    size = shot.get("size")
    if chars and size in ("close", "detail"):
        refs = [f"{c}_face" for c in chars]
    elif chars:
        refs = [f"{c}_body" for c in chars] + ([place] if place else [])
    elif size in ("close", "detail"):
        refs = []
    else:
        refs = [place] if place else []
    return refs[:MAX_REFS]


def keyframe_prompt(shot, bible, style, fmt, avail=None):
    """Prompt FLUX d'une image clé et identifiants de ses références (dans l'ordre : « image 1 » = la première).
    `avail` : fiches réussies seulement (fiche abandonnée en E5 : retirée avant la numérotation des images)."""
    st = STYLES.get(style, STYLES[DEFAULT_STYLE])
    refs = [r for r in choose_refs(shot, bible) if avail is None or r in avail]
    pos = {r: i + 1 for i, r in enumerate(refs)}
    chars = {c["id"]: c for c in bible.get("characters", [])}
    places = {p["id"]: p for p in bible.get("places", [])}
    named, later = set(), []

    def who(cid):
        c = chars[cid]
        img = pos.get(f"{cid}_face") or pos.get(f"{cid}_body")
        look = c["look"].rstrip(".")
        return f"{_role_phrase(c)} from image {img} ({look})" if img else f"{_role_phrase(c)} ({look})"

    def tag(m):
        cid, poss = m.group(1), m.group(2) or ""
        if cid not in chars:
            return "someone" + poss
        if cid in named:
            return _role_phrase(chars[cid]) + poss
        named.add(cid)
        if poss:  # « {C1}'s hands » : le look va dans une phrase à part, pas avant « 's »
            later.append(cid)
            return _role_phrase(chars[cid]) + poss
        return who(cid)

    text = re.sub(r"\{(C\d)\}('s|’s)?", tag, re.sub(r"\{P\d\}", "the place", shot.get("image") or ""))
    for cid in later:
        role = _role_phrase(chars[cid])
        text = _period(text) + f" {_cap(role)} is {who(cid).replace(role, 'the person', 1)}."
    for cid in shot.get("chars", []):
        if cid in chars and cid not in named:
            named.add(cid)
            text = _period(text) + " " + _cap(who(cid)) + " is there too."
    place = places.get(shot.get("place")) or next(iter(places.values()), {"look": FALLBACK_PLACES[0]})
    if shot.get("place") in pos:
        setting = f"The setting is the place from image {pos[shot['place']]}: {place['look'].rstrip('.')}."
    else:
        setting = f"Setting: {place['look'].rstrip('.')}."
    parts = [st["LEAD"], f"{SIZE_WORDS.get(shot.get('size'), 'Medium shot:')} {_period(_decap(text))}", setting,
             _period(_cap(bible.get("light") or DEFAULT_LIGHT)), COMPOSITION.get(fmt, COMPOSITION["16:9"]),
             f"Style: {st['TAG']}", f"Mood: {_period(bible.get('mood') or DEFAULT_MOOD)}"]
    return _clean(" ".join(p for p in parts if p)), refs


def motion_prompt(shot, bible, style, max_words=59):
    """Prompt de mouvement Wan : « {WAN} {mouvement} {caméra} », moins de 60 mots, sans redécrire le décor."""
    st = STYLES.get(style, STYLES[DEFAULT_STYLE])
    roles = {c["id"]: _role_phrase(c) for c in bible.get("characters", [])}
    text = re.sub(r"\{(C\d)\}", lambda m: roles.get(m.group(1), "someone"),
                  re.sub(r"\{P\d\}", "the place", shot.get("motion") or ""))
    text = _period(_cap(_clean(text))) or "Gentle natural movement."
    cam = CAMERA_TEXT.get(shot.get("camera"), CAMERA_TEXT["static"])
    budget = max_words - len(st["WAN"].split()) - len(cam.split())
    words = text.split()
    if len(words) > budget:
        text = _period(" ".join(words[:budget]).rstrip(" ,;:"))
    return _clean(f"{st['WAN']} {text} {cam}")


def _backup(shot, bible, style, fmt):
    """Plan de secours précalculé (repli de 2.6 et 2.8 : « prompt réduit, lieu seul, sans personnage »)."""
    fb = fallback_shot({"n": shot["n"], "place": shot.get("place")}, bible)
    prompt, refs = keyframe_prompt(fb, bible, style, fmt)
    return {"place": fb["place"], "camera": fb["camera"], "size": fb["size"], "refs": refs, "image_prompt": prompt,
            "motion_prompt": motion_prompt(fb, bible, style)}


def assemble(bible, segments, shots, style, fmt, seed, clip_id=None, song=None, stats=None, cut_shots=None):
    """storyboard.json (3.4). `shots` : plans écrits (n, chars, place, size, camera, role, image, motion) ;
    `cut_shots` : plans uniques de cuts.py (frames_src, reusable, segments...), recopiés dans chaque plan."""
    style = style if style in STYLES else DEFAULT_STYLE
    fmt = fmt if fmt in FORMATS else "16:9"
    seed = int(seed)
    meta_by_n = {s["n"]: s for s in cut_shots or []}
    segs = sorted([dict(g) for g in segments or []], key=lambda g: (g.get("k", 0), g["f0"]))
    uses = {}
    for g in segs:
        uses.setdefault(g.get("shot"), []).append(g.get("k"))
    out_shots, used_refs = [], set()
    for sh in sorted(shots, key=lambda s: s["n"]):
        n = sh["n"]
        meta = meta_by_n.get(n, {})
        prompt, refs = keyframe_prompt(sh, bible, style, fmt)
        backup = _backup(sh, bible, style, fmt)
        used_refs.update(refs)
        used_refs.update(backup["refs"])
        item = {k: v for k, v in meta.items()}
        item.update({
            "n": n, "segments": meta.get("segments") or uses.get(n, []), "role": sh["role"], "chars": sh["chars"],
            "place": sh["place"], "size": sh["size"], "camera": sh["camera"], "refs": refs, "image_prompt": prompt,
            "motion_prompt": motion_prompt(sh, bible, style), "frames_src": meta.get("frames_src"),
            "seed": seed + n, "reusable": bool(meta.get("reusable", False)), "status": "todo", "qa": None,
            "files": {"key": f"clip/cles/cle_{n:03d}.png", "video": f"clip/plans/plan_{n:03d}.mp4"},
            "fallback": bool(sh.get("fallback")), "text": {"image": sh["image"], "motion": sh["motion"]},
            "backup": backup})
        out_shots.append(item)
    for r in list(used_refs):
        if r.endswith("_face"):
            used_refs.add(r[:-5] + "_body")
    refs = [r for r in ref_specs(bible, style, fmt, seed) if r["id"] in used_refs]
    refs.sort(key=lambda r: {"character_body": 0, "character_face": 1, "place": 2}[r["kind"]])
    sizes = FORMATS[fmt]
    sb = {
        "version": 1, "id": clip_id, "format": fmt, "visual_style": style,
        "fps_src": FPS_SRC, "interp": INTERP, "fps_out": FPS_OUT,
        "video_size": list(sizes["video"]), "key_size": list(sizes["key"]), "out_size": list(sizes["out"]),
        "seed": seed, "style_post": STYLES[style]["POST"], "key_gray": style in GRAY_KEY,
        "song": song or {}, "bible": {k: v for k, v in bible.items() if k != "names"}, "refs": refs,
        "segments": segs, "shots": out_shots,
    }
    if stats is not None:
        sb["stats"] = stats
    return sb


# ---------------------------------------------------------------- contrôles d'ensemble


def _sequence_fixes(shots, ctx):
    """Corrections sûres sur l'ensemble : premier plan « establishing », jamais trois cadrages identiques de suite."""
    order = sorted(shots, key=lambda s: s["n"])
    if order and not order[0]["fallback"]:
        order[0]["role"] = "establishing"
    for i in range(2, len(order)):
        a, b, c = order[i - 2]["size"], order[i - 1]["size"], order[i]["size"]
        if a == b == c and not order[i]["fallback"]:
            alt = {"wide": "medium", "medium": "close" if order[i]["chars"] else "wide", "close": "medium",
                   "detail": "medium"}[c]
            order[i]["size"] = alt
            _warn(ctx, "size_rotated")


def _shows(shot, item):
    ids = item.get("ids") or []
    cs = [i for i in ids if i.startswith("C")]
    ps = [i for i in ids if i.startswith("P")]
    if ids:
        return all(c in shot["chars"] for c in cs) and (not ps or shot["place"] in ps)
    bag = set(_lemmas(shot["image"]))
    return _item_covered(item["what"], bag)


def _missing_coverage(bible, shots):
    miss = [m for m in bible.get("must_show", []) if not any(_shows(s, m) for s in shots)]
    for c in bible.get("characters", []):
        if not any(c["id"] in s["chars"] for s in shots):
            miss.append({"what": _role_phrase(c), "ids": [c["id"]]})
    for p in bible.get("places", []):
        if not any(p["id"] == s["place"] for s in shots):
            miss.append({"what": "this place", "ids": [p["id"]]})
    return miss


def _coverage_target(groups):
    for want in ("chorus", "bridge"):
        for g in groups:
            if g["label"] == want and len(g["slots"]) >= 1:
                return g
    return max(groups, key=lambda g: len(g["slots"])) if groups else None


# ---------------------------------------------------------------- orchestration


class Stop(Exception):
    """Arrêt demandé pendant le storyboard (clip supprimé) : levée par le rappel on_section, jamais remplacée par le
    storyboard de secours."""


def build(llm, p, timeline, segments, shots, song_meta=None, seed=None, on_section=None):
    """Storyboard complet (2.4 et 2.5 côté texte). `llm` : Ministral chargé, faux LLM de test ou None (secours).
    segments : créneaux de cuts.py (3.4 : k, f0, f1, xin, xout, section, label, occurrence, lines, shot, var,
    window) ; shots : plans uniques de cuts.py (n, segments, frames_src, reusable, climax facultatif).
    on_section(i, total) : appelé avant chaque section (avancement, ordre d'arrêt, échéance) ; il peut lever Stop, ou
    renvoyer "gabarit" pour écrire les sections restantes sans LLM (plans de secours, plus de réécriture de
    couverture ; la vérification des personnes réelles reste faite par le LLM sur ce qu'il a déjà écrit).
    Renvoie le dictionnaire de storyboard.json, statistiques comprises (clé « stats »)."""
    t0 = time.time()
    p = p or {}
    seed = int(seed if seed is not None else (p.get("seed") or 8000))
    ctx = context(p, timeline, song_meta, segments)
    stats = ctx["stats"]
    call = _Caller(llm, stats)

    # Titre d'un import : nettoyé puis contrôlé (3.3.1) avant d'être montré au LLM.
    if ctx["source"] == "import" and ctx["title"]:
        flagged = realness_check(call, [ctx["title"]], default=[0], ctx=ctx)
        ctx["title_ok"] = not flagged and not _find_words(ctx["title"], FORBIDDEN)

    items = request_items(call, ctx) if ctx["has_request"] else []
    bible = write_bible(call, ctx)

    groups = section_plan(segments, shots, timeline, ctx)
    written = {}
    first_of = {}
    sec_call = call
    for gi, g in enumerate(groups):
        if on_section is not None and on_section(gi, len(groups)) == "gabarit" and sec_call is call:
            sec_call = _Caller(None, stats)
            stats["template_sections"] = len(groups) - gi
            _warn(ctx, "deadline_template")
            log(f"Storyboard : échéance proche, {len(groups) - gi} section(s) sur {len(groups)} écrites sans LLM")
        shown = []
        if g["occurrence"] > 1 and g["label"] in first_of:
            shown = [written[s["n"]] for s in first_of[g["label"]]["slots"] if s["n"] in written][:6]
        prev = written.get(g["prev"]) if g.get("prev") is not None else None
        g["seen_before"] = list(ctx["places_seen"])
        res = write_section(sec_call, bible, g, g["slots"], shown, prev, ctx)
        for sh in res:
            written[sh["n"]] = sh
        first_of.setdefault(g["label"], g)
        # Dernier refrain : il contient le point culminant.
        for s, sh in zip(g["slots"], res):
            if s.get("climax") and not sh["fallback"]:
                sh["role"] = "climax"

    # Couverture : chaque must_show, chaque personnage et chaque lieu au moins une fois (une seule réécriture).
    miss = _missing_coverage(bible, list(written.values()))
    if miss and groups and not bible.get("fallback") and sec_call is call:
        tg = _coverage_target(groups)
        before = len(miss)
        saved_seen = list(ctx["places_seen"])
        ctx["places_seen"] = list(tg.get("seen_before", []))
        res = write_section(call, bible, tg, tg["slots"], (), None, ctx, must=miss[:5])
        ctx["places_seen"] = saved_seen
        trial = dict(written)
        for sh in res:
            trial[sh["n"]] = sh
        if sum(sh["fallback"] for sh in res) <= sum(written[s["n"]]["fallback"] for s in tg["slots"]) and \
                len(_missing_coverage(bible, list(trial.values()))) < before:
            written = trial
        stats["coverage_call"] = True
    shots_now = list(written.values())
    stats["missing_must_show"] = sum(1 for m in bible.get("must_show", []) if not any(_shows(s, m) for s in shots_now))

    # Personnes réelles et marques : un appel sur les looks de la bible et toutes les lignes des plans.
    _realness_pass(call, bible, groups, written, ctx)

    # Plans orphelins (aucun segment) : secours, pour qu'aucun plan demandé par cuts.py ne manque.
    for s in shots or []:
        if s["n"] not in written:
            written[s["n"]] = fallback_shot({"n": s["n"]}, bible)
            stats["fallback_shots"] += 1
            _warn(ctx, "orphan_shot")

    shot_list = list(written.values())
    _sequence_fixes(shot_list, ctx)
    stats["shots"] = len(shot_list)
    stats["fallback_shots"] = sum(1 for s in shot_list if s["fallback"])
    stats["sections_written"] = len(groups)
    stats["seconds"] = round(time.time() - t0, 1)
    toks = [c.get("tokens") for c in stats["calls"] if c.get("tokens")]
    secs = sum(c.get("seconds", 0) for c in stats["calls"] if c.get("tokens"))
    stats["tokens"] = int(sum(toks))
    stats["tokens_per_s"] = round(sum(toks) / secs, 1) if secs else None
    stats["truncated"] = sum(1 for c in stats["calls"] if c.get("truncated"))
    stats["llm_errors"] = sum(1 for c in stats["calls"] if c.get("error"))
    stats["degraded"] = bool(llm is None or (stats["calls"] and all(c.get("empty") for c in stats["calls"])))
    stats["bible_fallback"] = bool(bible.get("fallback"))
    stats["items"] = len(items)
    tl = timeline or {}
    song = {"duration_s": tl.get("duration_s") or p.get("songDurationS"), "bpm": tl.get("bpm"),
            "beats_per_bar": tl.get("beats_per_bar"), "language": ctx["language"], "mix": ctx["mix"],
            "lyrics_source": ctx["lyrics_source"],
            "timing_source": ((tl.get("src") or {}).get("lines")) or "regular"}
    sb = assemble(bible, segments, shot_list, ctx["visual_style"], ctx["format"], seed, clip_id=p.get("id"),
                  song=song, stats=stats, cut_shots=shots)
    log(f"Storyboard : {len(groups)} sections écrites, {stats['shots']} plans, {stats['fallback_shots']} de secours, "
        f"{stats['repairs']} réparations, {len(stats['calls'])} appels, {stats['seconds']} s")
    return sb


def _realness_pass(call, bible, groups, written, ctx):
    lines, where = [], []
    for c in bible.get("characters", []):
        lines.append(f"{c['role']}: {c['look']}")
        where.append(("char", c["id"]))
    for pl in bible.get("places", []):
        lines.append(pl["look"])
        where.append(("place", pl["id"]))
    if bible.get("motif"):
        lines.append(bible["motif"])
        where.append(("motif", None))
    for n in sorted(written):
        sh = written[n]
        if sh["fallback"]:
            continue
        lines.append(_plain(sh["image"], bible))
        where.append(("shot", n))
        lines.append(_plain(sh["motion"], bible))
        where.append(("shot", n))
    flagged = realness_check(call, lines, ctx=ctx)
    if not flagged:
        return
    ctx["stats"]["realness_flagged"] = len(flagged)
    bad_chars = sorted({where[i][1] for i in flagged if where[i][0] == "char"})
    bad_places = sorted({where[i][1] for i in flagged if where[i][0] == "place"})
    bad_shots = sorted({where[i][1] for i in flagged if where[i][0] == "shot"})
    if any(where[i][0] == "motif" for i in flagged):
        bible["motif"] = ""
    # Bible : une réécriture des looks signalés, puis contrôle ; sinon look générique.
    if bad_chars or bad_places:
        problems = [f"character {c}: {REALNESS_FIX}" for c in bad_chars] + \
                   [f"place {p}: {REALNESS_FIX}" for p in bad_places]
        text = call("bible_realness", SYSTEM_BIBLE, bible_user(ctx), TEMPERATURE["repair"], MAX_TOKENS["bible"],
                    [(json.dumps({k: v for k, v in bible.items() if k not in ("fallback", "salvaged")},
                                 ensure_ascii=False), repair_message(problems))])
        nb = _normalize_bible(parse_json(text), ctx) or {"characters": [], "places": []}
        new_c = {c["id"]: c for c in nb["characters"]}
        new_p = {p["id"]: p for p in nb["places"]}
        recheck, rw = [], []
        for c in bible["characters"]:
            if c["id"] in bad_chars:
                cand = new_c.get(c["id"])
                if cand and _wc(cand["look"]) >= 8 and not _text_problems("c", f"{c['role']}: {cand['look']}",
                                                                          ctx, True):
                    c["look"] = cand["look"]
                    recheck.append(f"{c['role']}: {c['look']}")
                    rw.append(("char", c))
                else:
                    c["look"] = _generic_look(c["role"])
        for pl in bible["places"]:
            if pl["id"] in bad_places:
                cand = new_p.get(pl["id"])
                if cand and _wc(cand["look"]) >= 8 and not _text_problems("p", cand["look"], ctx):
                    pl["look"] = cand["look"]
                    recheck.append(pl["look"])
                    rw.append(("place", pl))
                else:
                    pl["look"] = FALLBACK_PLACES[(int(pl["id"][1]) - 1) % len(FALLBACK_PLACES)]
        for i in realness_check(call, recheck, ctx=ctx):
            kind, obj = rw[i]
            if kind == "char":
                obj["look"] = _generic_look(obj["role"])
            else:
                obj["look"] = FALLBACK_PLACES[(int(obj["id"][1]) - 1) % len(FALLBACK_PLACES)]
    # Plans : une réécriture par section concernée, puis contrôle ; sinon plan de secours.
    if bad_shots:
        rewritten = []
        for g in groups:
            ns = [s["n"] for s in g["slots"] if s["n"] in bad_shots]
            if not ns:
                continue
            keep = {s["n"]: written[s["n"]] for s in g["slots"] if s["n"] not in ns}
            slots = g["slots"]
            user_fix = repair_message([f"shot {n}: {REALNESS_FIX}" for n in ns])
            prev_json = json.dumps({"shots": [{k: written[s["n"]][k] for k in
                                               ("n", "chars", "place", "size", "camera", "role", "image", "motion")}
                                              for s in slots]}, ensure_ascii=False)
            text = call("section_realness", SYSTEM_SECTION, section_user(bible, g, slots), TEMPERATURE["repair"],
                        section_max_tokens(len(slots)), [(prev_json, user_fix)])
            loose = dict(ctx, has_request=False)
            lst = _shot_list(parse_json(text)) or []
            raw_by_n = {}
            for r in lst:
                try:
                    raw_by_n[int(r.get("n"))] = r
                except Exception:
                    continue
            for s in slots:
                if s["n"] in keep:
                    continue
                sh = _normalize_shot(raw_by_n.get(s["n"]), s, bible)
                if raw_by_n.get(s["n"]) is not None and not _shot_problems(sh, bible, loose, ()):
                    written[s["n"]] = sh
                    rewritten.append(sh)
                else:
                    written[s["n"]] = fallback_shot(s, bible)
        lines2, idx2 = [], []
        for sh in rewritten:
            lines2 += [_plain(sh["image"], bible), _plain(sh["motion"], bible)]
            idx2 += [sh["n"], sh["n"]]
        for i in realness_check(call, lines2, ctx=ctx):
            n = idx2[i]
            written[n] = fallback_shot({"n": n, "place": written[n]["place"]}, bible)


def make(p, timeline, segments, shots, song_meta=None, seed=None, llm=None, path=None, allow_degraded=True,
         on_section=None):
    """Point d'entrée pour clip.py : charge Ministral (sauf LLM fourni), écrit le storyboard, décharge le modèle,
    écrit storyboard.json si `path` est donné. Si le modèle ne se charge pas, ou si l'écriture échoue (sortie du LLM
    inattendue), et allow_degraded : storyboard de secours (stats["degraded"] = True, stats["build_error"]) ; sinon
    l'exception remonte. Stop (rappel on_section) remonte toujours."""
    own = llm is None
    if own:
        try:
            llm = load_llm()
        except Exception as e:
            if not allow_degraded:
                raise
            log(f"Storyboard : Ministral indisponible ({type(e).__name__}), storyboard de secours")
            llm = None
    try:
        try:
            sb = build(llm, p, timeline, segments, shots, song_meta=song_meta, seed=seed, on_section=on_section)
        except Stop:
            raise
        except Exception as e:
            if not allow_degraded or llm is None:
                raise
            err = f"{type(e).__name__}: {e}"[:200]
            log(f"Storyboard : échec de l'écriture avec le LLM ({err}), storyboard de secours")
            sb = build(None, p, timeline, segments, shots, song_meta=song_meta, seed=seed, on_section=on_section)
            sb["stats"]["degraded"] = True
            sb["stats"]["build_error"] = err
    finally:
        if own and llm is not None:
            unload(llm)
    if path:
        write_json(sb, path)
    return sb


def write_json(sb, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sb, f, ensure_ascii=False, indent=1)
    return path
