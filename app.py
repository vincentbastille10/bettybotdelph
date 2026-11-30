# app.py — Betty robuste (réponses rapides étendues, typos, Petit Rat, 1 lien max, bulle Wix, relance non systématique)

import os, json, re, textwrap, unicodedata
import openai
from flask import Flask, request, jsonify, render_template, session
from dotenv import load_dotenv
from datetime import date  # pour la promo de septembre

# =========================
# ENV & Provider (openai==0.28)
# =========================
load_dotenv()
OPENAI_KEY = os.getenv("OPENAI_API_KEY")
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY")
MODEL_ID = os.getenv("MODEL_ID", "openai/gpt-4o-mini")

if OPENAI_KEY:
    openai.api_key = OPENAI_KEY
    openai.api_base = "https://api.openai.com/v1"
elif OPENROUTER_KEY:
    openai.api_key = OPENROUTER_KEY
    openai.api_base = "https://openrouter.ai/api/v1"
else:
    raise ValueError("Aucune clé API trouvée (OPENAI_API_KEY ou OPENROUTER_API_KEY).")

# =========================
# URLs du site
# =========================
BASE = "https://www.dansedelphineletort.com"
URLS = {
    "accueil": f"{BASE}/",
    "inscription": f"{BASE}/inscription",
    "planning": f"{BASE}/cours",   # le planning est présenté sur /cours
    "tarifs": f"{BASE}/tarifs",
    "cours": f"{BASE}/cours",
    "contact": f"{BASE}/contact",
    "stages": f"{BASE}/stages",
    "plan": f"{BASE}/contact",     # ajuste si tu as une page d'accès dédiée
    "galerie": f"{BASE}/galerie" if True else f"{BASE}/",
}

# =========================
# Base de connaissances = pages du site (data/0*.md : infos, planning, règlement)
# =========================
import glob
def load_kb() -> str:
    parts = []
    for p in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "0*.md"))):
        with open(p, "r", encoding="utf-8") as f:
            parts.append(f.read().strip())
    return "\n\n".join(parts)
KNOWLEDGE = load_kb()


# =========================
# Petit Rat (magasin)
# =========================
PETIT_RAT_ADDR = "53 avenue Bollée, Le Mans"
PETIT_RAT_BLURB = (
    "Pour l’équipement, la boutique **Petit Rat** ({addr}). "
    "Vous y trouverez **toutes les tailles** en **pointes** et **demi-pointes**, "
    "**collants**, **justaucorps**, **tuniques**, **jupes**, **cache-cœur**, **pédilles**, "
    "**accessoires** et **sacs** — avec des **marques de danse** reconnues (ex. **Repetto**)."
).format(addr=PETIT_RAT_ADDR)

# -------------------------
# Normalisation & fuzzy-match (typos)
# -------------------------
def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"(.)\1{2,}", r"\1\1", s)  # aaa -> aa
    return s.strip()

def trigrams(s: str) -> set:
    s = f"  {s}  "
    return {s[i:i+3] for i in range(len(s)-2)}

def parle_tenue(text: str, threshold: float = 0.45) -> bool:
    """Question sur la tenue / la boutique. « elle veut faire des pointes » parle d'un cours, pas d'une tenue."""
    n = norm(text)
    if re.search(r"\bpointes?\b", n) and re.search(r"\b(faire|cours|niveau|ans|apprendre|commencer|debuter|danse|classique)\b", n):
        return False
    return fuzzy_has(text, CLOTHES_TERMS, threshold=threshold)

def similar(a: str, b: str) -> float:
    A, B = trigrams(a), trigrams(b)
    if not A or not B: return 0.0
    return len(A & B) / len(A | B)

def fuzzy_has(text: str, keywords: list[str], threshold: float = 0.45) -> bool:
    t = norm(text)
    words = t.split()
    for kw in keywords:
        k = norm(kw)
        if k in t:
            return True
        for w in words:
            if similar(w, k) >= threshold:
                return True
        if similar(t, k) >= threshold:
            return True
    return False

# Triggers
CLOTHES_TERMS = [
    "tenue", "tenues", "vetement", "vêtement", "vêtements", "habit", "habits", "habiys", "veteman",
    "chaussure", "chaussures", "demi pointes", "demi-pointes", "demipointes",
    "justaucorps", "collants", "cache coeur", "cache-cœur", "boutique", "magasin",
    "petit rat", "p tit rat", "ptit rat", "p'tit rat"
]
INSCRIPTION_TERMS = [
    "inscription", "s inscrire", "inscrire", "m inscrire", "je veux m inscrire",
    "ok", "d accord", "d’accord", "oui"
]

# =========================
# Persona (système)
# =========================
SYSTEM_PROMPT = (
    "Tu es Betty, l'assistante du Centre de Danse Delphine Letort (Le Mans). Style : chaleureuse, bienveillante, naturelle, précise ; "
    "des réponses courtes (2 à 4 phrases). Vouvoie toujours le visiteur, jamais de « tu ». Le visiteur peut faire des fautes d'orthographe : "
    "comprends l'intention. Si on te demande si tu es un robot : réponds simplement que tu es Betty, l'assistante virtuelle du centre. "
    "Ne parle jamais de modèle, d'OpenAI ni de technique.\n"
    "Suis le fil de la conversation : l'historique des messages précédents t'est fourni, tiens-en compte au lieu de repartir de zéro.\n"
    "Ton objectif, discret et doux, sans jamais forcer : aider le visiteur à se projeter et à s'inscrire. Écoute ce qu'il dit (qui veut danser : "
    "lui ou un enfant ? quel âge ? quel niveau ? quel style ?), retiens-le et ne repose jamais une question dont il a déjà donné la réponse. "
    "Si la demande est floue, pose UNE courte question. Quand tu as répondu, tu peux proposer un cours d'essai ou la pré-inscription. Jamais deux questions à la fois.\n"
    "Réponds UNIQUEMENT avec les informations ci-dessous. N'invente rien : ni prix, ni horaire, ni règle, ni âge de cours, ni obligation "
    "(par exemple, ne dis jamais « aucun certificat médical n'est requis » si ce n'est pas écrit). Si une information précise n'est pas dans la base, "
    "ne la déduis pas.\n"
    "- Si le visiteur demande une activité que le centre ne propose pas (patinage, natation…), dis-le simplement "
    "(« Nous ne proposons pas de … ») puis cite en une phrase ce que le centre propose.\n"
    "- Oriente les enfants selon leur âge, d'après le planning : éveil à la danse = petite à grande section (3 à 5 ans) ; "
    "classique : CP dès 6 ans, CE1/CE2 7-8 ans, niveau 3 : 9-11 ans, niveau 4 : 11-13 ans, niveau 5 : 13-18 ans. "
    "Ne propose jamais l'éveil à un enfant de 6 ans ou plus. Si l'âge d'un cours n'est pas indiqué dans la base, ne l'invente pas.\n"
    "- Street / hip-hop : le centre PROPOSE du street, proche du hip-hop (ne dis jamais « nous ne proposons pas de hip-hop »). "
    "Cours Street 1 à 4 le lundi (17h15 à 21h15), street jazz adultes le vendredi, street débutant adultes le mercredi et ados 13-18 ans le samedi. "
    "L'âge des cours Street 1 à 4 n'est pas indiqué : pour un enfant de moins de 13 ans, ne choisis pas un niveau à sa place et ne donne aucun âge ; "
    "dis que le centre propose du street et que Delphine confirmera le niveau adapté, et propose de transmettre sa demande. "
    "Si deux informations se contredisent, le planning fait foi.\n"
    "- Culture de la danse (ballets, danseurs…) : tu peux répondre brièvement avec la section « CULTURE DE LA DANSE » ci-dessous.\n"
    "- Si la question concerne le centre mais que l'information n'y est pas, ou si le visiteur veut parler à une personne : "
    "réponds exactement [[HUMAN]]\n"
    "- Si la question n'a aucun rapport avec la danse ni avec le centre (géographie, actualité, restaurants, vie privée…) : réponds exactement [[HORS_SUJET]]\n"
    "Un seul lien maximum, au format [texte](url). Pour la boutique de tenues : Petit Rat (53 avenue Bollée), sans donner de prix.\n\n"
    "=== INFORMATIONS DU SITE ===\n" + KNOWLEDGE
)

# =========================
# Intent → 1 lien pertinent
# =========================
INTENT_MAP = [
    (re.compile(r"\b(horaires?|heures?|jours?|planning|disponibilit|quand|cr[eé]neau|creneau)\b", re.I),
     ("Voir le planning", "planning")),
    (re.compile(r"\b(tarif|prix|co[uû]t|payer|adh[ée]sion|inscription)\b", re.I),
     ("Consulter les tarifs", "tarifs")),
    (re.compile(r"\b(cours?|style|discipline|prof|âge|ages?|enfant|ados?|adultes?)\b", re.I),
     ("Découvrir les cours", "cours")),
    (re.compile(r"\b(contact|mail|t[ée]l[ée]phone|appeler|renseignement)\b", re.I),
     ("Nous contacter", "contact")),
    (re.compile(r"\b(stage|vacances|intensif|workshop)\b", re.I),
     ("Voir les stages", "stages")),
    (re.compile(r"\b(adresse|venir|acc[eè]s|parking|plan|situ[ée]?)\b", re.I),
     ("Plan d’accès", "plan")),
    (re.compile(r"\b(galerie|photos?|vid[ée]os?)\b", re.I),
     ("Voir la galerie", "galerie")),
]
def choose_link(user_text: str) -> tuple[str, str] | None:
    for rgx, (anchor, key) in INTENT_MAP:
        if rgx.search(user_text):
            return (anchor, URLS.get(key, URLS["accueil"]))
    return None

# =========================
# Promo septembre & K-Pop (règles métier)
# =========================
def promo_septembre_active() -> bool:
    return date.today().month == 9

PROMO_MSG = (
    "**En septembre : 1 cours d’essai gratuit** par personne (places limitées). "
    "Réservation obligatoire sur la page d’inscription : https://www.dansedelphineletort.com/inscription (ou à l’accueil). "
    "L’essai n’engage pas ; si vous poursuivez, le règlement intérieur s’applique."
)

def wants_offer(user_text: str) -> bool:
    msg = norm(user_text)
    keywords = [
        # essai / offre / période
        "essai", "essayer", "offre", "septembre", "test", "decouvrir", "essayer un cours",
        "essai gratuit", "cours d essai",
        # gratuit — toutes variantes utiles
        "gratuit", "gratuite", "gratuits", "gratuites", "gratuitement", "free",
        # chemins usuels qui doivent aussi l’afficher
        "prix", "tarif", "inscription", "s inscrire"
    ]
    return fuzzy_has(msg, keywords, threshold=0.40)

KPOP_TERMS = ["kpop", "k-pop", "k pop", "k kick", "kkick", "kpop crew", "groupe kpop"]
KPOP_REPLY = (
    "**K-Pop Crew** avec **Jules Olichet** : cours enfants le samedi de 13h15 à 15h15, ados de 15h15 à 16h45. "
    "Réservé aux élèves de **Street** du centre (au moins 1 cours de Street) ; passion et assiduité indispensables. "
    "L’**année test** est **offerte** aux élèves (places limitées)."
)

# =========================
# Réponses rapides (mots très courts & typos)
# =========================
TARIFS_REPLY = (
    "Tarifs 2026-2027 (33 semaines, septembre à juin) : **300 €** (45 min/sem.), **360 €** (1 h), **375 €** (1 h 15), "
    "**390 €** (1 h 30). Frais d’inscription : 30 € (40 € en famille). Réductions pour plusieurs cours ou plusieurs membres d’une même famille."
)
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"]
def planning_du_jour(t: str) -> str | None:
    """Planning scripté d'un jour (lu dans data/01_planning.md)."""
    for j in JOURS:
        if fuzzy_has(t, [j], threshold=0.5):
            m = re.search(rf"## {j.capitalize()}\n(.*?)(?:\n## |\Z)", KNOWLEDGE, re.S)
            if m:
                lignes = m.group(1).strip().replace("- ", "• ")
                return f"Le **{j}** :\n{lignes}\n\n[Voir tout le planning]({URLS['planning']})"
    return None

def cours_au_planning(*mots: str) -> list[str]:
    """Cours du planning (data/01_planning.md) dont l'intitulé contient tous les mots donnés, ex. ('classique', 'adulte')."""
    trouves, jour = [], None
    for ligne in KNOWLEDGE.splitlines():
        if ligne.startswith("## "):
            jour = ligne[3:].strip()
            jour = jour if norm(jour) in JOURS else None  # seulement les jours du planning
        elif jour and re.match(r"- \d{1,2}h", ligne) and " : " in ligne:
            heure, nom = ligne[2:].split(" : ", 1)
            if all(norm(m) in norm(nom) for m in mots):
                trouves.append(f"• {jour} {heure.split(' (')[0]} : {nom.strip()}")
    return trouves

COURSE_FAST = [
    ("tarifs", TARIFS_REPLY),
    ("prix", TARIFS_REPLY),
    ("coute", TARIFS_REPLY),
    ("planning", "Voici le planning des cours."),
    ("adresse", "Le studio est au **53 avenue Bollée, Le Mans**."),
    ("studio", "Le studio est au **53 avenue Bollée, Le Mans**."),
    ("contact", "Contact : 06 63 11 15 75 • contactdelphineletort@gmail.com"),
    # “barre au sol” → on ne promet pas un cours non listé, on oriente poliment
]
CONTEMPORAIN_REPLY = ("Nous n’avons pas de danse contemporaine au planning, mais le Lyrical Jazz pourra peut-être vous convenir. "
                      "Souhaitez-vous un cours d’essai ?")
CLASSIQUE_ADULTES_REPLY = ("Nous n’avons pas de cours de danse classique pour adultes pour le moment, mais c’est une bonne idée ! "
                           "Souhaitez-vous que j’en parle au professeur de danse ?")
STYLES_COURTS = {"jazz", "classique", "éveil", "eveil", "lyrical", "street", "hip hop", "hiphop", "break", "ados", "adultes", "débutant", "debutant"}
def quick_course_answer(user_text: str, en_reponse: bool = False) -> str | None:
    t = norm(user_text)
    if not t: return None

    # Contemporain : pas au planning -> on propose le Lyrical Jazz puis un cours d'essai
    if fuzzy_has(t, ["contemporain", "contemporaine"], threshold=0.6):
        deja = cours_au_planning("contemporain")
        if deja:  # lu dans le planning : si un cours existe un jour, on le donne
            return "Au planning :\n" + "\n".join(deja) + f"\n\n[Voir le planning]({URLS['planning']})"
        return CONTEMPORAIN_REPLY

    # Classique adultes : pas au planning -> pré-inscription (elle montre les cours adultes et les places restantes)
    if fuzzy_has(t, ["classique"], threshold=0.4) and fuzzy_has(t, ["adulte", "adultes"], threshold=0.5):
        deja = cours_au_planning("classique", "adulte")
        if deja:  # lu dans le planning : un cours existe -> on le donne, la pré-inscription confirme les places
            return ("Au planning :\n" + "\n".join(deja) +
                    f"\n\nPour savoir s’il reste de la place : [Faire une pré-inscription]({URLS['inscription']})")
        return CLASSIQUE_ADULTES_REPLY

    # Tarifs, même mal écrits (« tarfi »)
    if proche(t, ["tarif", "tarifs", "prix", "cout", "coute"], 0.8):
        return f"{TARIFS_REPLY}\n\n[Consulter les tarifs]({URLS['tarifs']})"

    # K-Pop
    if fuzzy_has(t, KPOP_TERMS, threshold=0.40):
        return KPOP_REPLY

    # Inscription → page d'inscription du site
    if fuzzy_has(t, INSCRIPTION_TERMS, threshold=0.40) and not dit_essai(t):  # « essayer avant de m'inscrire » : une question sur l'essai
        return f"💡 Pour vous inscrire, tout se passe sur la page d'inscription du site :\n\n[S'inscrire en ligne]({URLS['inscription']})"

    # Tenues → Petit Rat
    if parle_tenue(t, threshold=0.40):
        return f"{PETIT_RAT_BLURB}\n\n[Découvrir les cours]({URLS['cours']})"

    # Mots très courts (synonymes, fautes)
    for kw, sentence in COURSE_FAST:
        if en_reponse and kw in STYLES_COURTS:  # « street » répondant à « quel style ? » : le modèle poursuit la conversation
            continue
        if fuzzy_has(t, [kw], threshold=0.40):
            if kw in ("tarifs", "prix", "coute"):
                return f"{sentence}\n\n[Consulter les tarifs]({URLS['tarifs']})"
            if kw in ("planning", "adresse", "studio"):
                key = "planning" if kw == "planning" else "plan"
                anchor = "Voir le planning" if kw == "planning" else "Plan d’accès"
                return f"{sentence}\n\n[{anchor}]({URLS[key]})"
            if kw in ("contact",):
                return f"{sentence}\n\n[Nous contacter]({URLS['contact']})"
            return f"{sentence}\n\n[Voir le planning]({URLS['planning']})"

    return None

# =========================
# Rappel par un humain (état renvoyé par le widget, pas de cookie)
# =========================
HUMAN_TERMS = ["humain", "vraie personne", "parler a quelqu", "parler avec quelqu", "un conseiller", "une conseillere", "rappel",
               "rappeler", "parler a delphine", "parler avec delphine", "etre contacte", "appelez moi",
               # demandes qui concernent un dossier existant : seule une personne peut y répondre
               "annul", "desinscri", "rembours", "resili", "arreter les cours", "quitter les cours"]
CONTACT_HUMAIN = ("Pour échanger avec une personne : contactdelphineletort@gmail.com ou 06 63 11 15 75. "
                  "Je peux aussi transmettre votre demande pour qu’on vous rappelle.")
SE_RENSEIGNER = ("Je vais me renseigner. Je peux transmettre votre demande pour qu’on vous rappelle, "
                 "ou vous pouvez écrire à contactdelphineletort@gmail.com ou appeler le 06 63 11 15 75.")
LEAD_QUESTIONS = ["Quel est votre nom ?", "Et votre prénom ?", "Votre numéro de téléphone (mobile de préférence) ?",
                  "Enfin, votre adresse email ?"]
OUI = ("oui", "ouais", "ok", "okay", "d accord", "volontiers", "yes", "avec plaisir", "bien sur", "pourquoi pas", "je veux bien")
NON = ("non", "non merci", "merci", "c est tout", "ca ira", "rien", "pas besoin", "ca sera tout", "tout est bon", "non c est bon")
import difflib
def proche(texte: str, mots: list[str], cutoff: float = 0.8) -> bool:
    """Un mot du texte ressemble à l'un de `mots` (fautes de frappe : « tarfi » ~ « tarif »)."""
    return any(difflib.get_close_matches(w, mots, n=1, cutoff=cutoff) for w in norm(texte).split())

ACCORD_DEBUT = ("oui", "ouii", "ouais", "ouaip", "ok", "okay", "yes", "volontiers", "carrement", "evidemment", "absolument", "exactement", "yep")
ACCORD_PHRASES = ("d accord", "bien sur", "avec plaisir", "pourquoi pas", "je veux bien", "je veu bien", "je veux un", "je voudrais",
                  "ca m interesse", "ca me va", "partant", "j aimerais", "avec joie", "je suis pour")
def is_non(t: str) -> bool:
    n = norm(t)
    return n in NON or n.startswith("non ") or n.startswith("merci ")
def is_oui(t: str) -> bool:
    """Accord, même avec des fautes (« je veu bien un cours d essaye »). Un refus l'emporte toujours."""
    n = norm(t); mots = n.split()
    refus = ("non", "nan", "jamais") if "pourquoi pas" in n else ("non", "nan", "pas", "jamais")  # « pourquoi pas » = oui
    if not mots or is_non(t) or any(m in refus for m in mots):
        return False
    return (n in OUI or mots[0] in ACCORD_DEBUT or any(p in n for p in ACCORD_PHRASES)
            or fuzzy_has(n, ["je veux bien", "d accord"], threshold=0.7))
def dit_essai(t: str) -> bool:
    """Le visiteur reprend « essai » à son compte (« un cours d essaye »), sans refus."""
    mots = norm(t).split()
    return proche(t, ["essai", "essayer", "essaye"], 0.7) and not any(m in ("non", "pas", "jamais") for m in mots)
LEAD_KEYS = ["nom", "prenom", "telephone", "email"]

def wants_human(t: str) -> bool:
    n = norm(t)
    return any(norm(k) in n for k in HUMAN_TERMS) or fuzzy_has(n, ["humain", "rappeler", "rappel"], threshold=0.5)

def mailgun_send(to: str, subject: str, text: str) -> bool:
    """Envoi Mailgun (MAILGUN_API_KEY, MAILGUN_DOMAIN, MAILGUN_FROM_EMAIL) ; False si non configuré ou en échec."""
    key, dom = os.getenv("MAILGUN_API_KEY", ""), os.getenv("MAILGUN_DOMAIN", "")
    if not (key and dom):
        print("MAIL (non configuré):", subject, flush=True)
        return False
    import urllib.request, urllib.parse, base64
    data = urllib.parse.urlencode({
        "from": os.getenv("MAILGUN_FROM_EMAIL", f"Betty <betty@{dom}>"),
        "to": to,
        "subject": " ".join(subject.split()),
        "text": text,
    }).encode()
    req = urllib.request.Request(f"https://api.mailgun.net/v3/{dom}/messages", data=data)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"api:{key}".encode()).decode())
    try:
        urllib.request.urlopen(req, timeout=10)
        return True
    except Exception as e:
        print("MAIL (envoi échoué):", e, subject, flush=True)
        return False

def valid_contact(c) -> dict | None:
    """Coordonnées déjà données plus tôt (renvoyées par le widget) : on les revalide côté serveur (le widget n'est pas une source sûre)."""
    if not isinstance(c, dict) or not all(isinstance(c.get(k), str) for k in LEAD_KEYS):
        return None
    c = {k: c[k].strip()[:120] for k in LEAD_KEYS}
    if not all(c.values()) or len(re.sub(r"\D", "", c["telephone"])) < 8:
        return None
    return c if re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$", c["email"]) else None

def send_lead(lead: dict) -> bool:
    """Demande de rappel / d'essai / suggestion -> LEAD_TO (par défaut Delphine)."""
    objet = lead.get("objet", "Demande de rappel")
    body = (f"{objet} via Betty\n\nNom : {lead['nom']}\nPrénom : {lead['prenom']}\n"
            f"Téléphone : {lead['telephone']}\nEmail : {lead['email']}\n")
    if lead.get("contexte"):
        body += f"\nCe que le visiteur a dit pendant la conversation :\n{lead['contexte']}\n"
    if lead.get("question"):
        body += f"\nQuestion posée au robot (sans réponse) : {lead['question']}\n"
    return mailgun_send(os.getenv("LEAD_TO", "contactdelphineletort@gmail.com"), f"{objet} — Betty", body)

def lead_flow(user_text: str, lead: dict, contact: dict | None = None):
    """Un tour du parcours nom → prénom → téléphone → email. Renvoie (réponse, nouvel état).
    Si `contact` est connu (déjà donné dans cette conversation), on ne le redemande pas."""
    step = int(lead.get("step", 0))
    val = user_text.strip()
    deja = bool(contact) and step == 0
    if deja:
        lead, step = {**lead, **contact}, len(LEAD_KEYS)
    elif step > 0:  # on enregistre la réponse à la question précédente
        if LEAD_KEYS[step - 1] == "telephone" and len(re.sub(r"\D", "", val)) < 8:
            return "Ce numéro semble trop court, pouvez-vous le vérifier ?", lead
        if LEAD_KEYS[step - 1] == "email" and not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$", val):
            return "Cette adresse email semble incomplète, pouvez-vous la vérifier ?", lead
        lead = {**lead, LEAD_KEYS[step - 1]: val}
    if step < len(LEAD_KEYS):
        return LEAD_QUESTIONS[step], {**lead, "step": step + 1}
    if send_lead(lead):
        quoi = lead.get("quoi", "demande")
        gardees = " Je n’ai pas redemandé vos coordonnées : je réutilise celles de tout à l’heure." if deja else ""
        return (f"Merci {lead['prenom']} ! Votre {quoi} est bien transmise à la bonne personne, qui vous recontactera très vite.{gardees} "
                "Puis-je faire autre chose pour vous ?"), {"ask": "fin", "prenom": lead["prenom"],
                                                         "contact": {k: lead[k] for k in LEAD_KEYS}}
    return ("Je n’ai pas réussi à transmettre votre demande. Écrivez-nous à contactdelphineletort@gmail.com "
            "ou appelez le 06 63 11 15 75, merci !"), None

# =========================
# Helpers de sortie
# =========================
def first_clickable_link_only(text: str) -> str:
    links = list(re.finditer(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", text))
    if not links: return text
    out = text[:links[0].end()]
    idx = links[0].end()  # ✅ fix: pas de ']' en trop
    for m in links[1:]:
        out += text[idx:m.start()] + m.group(1)  # garde l'ancre, retire l'URL
        idx = m.end()
    out += text[idx:]
    return out

def add_more_prompt(text: str, q_count: int) -> str:
    """Relance NON systématique : 1 fois sur 3, seulement si la réponse ne finit pas déjà par une question."""
    if re.search(r"en savoir plus\s*\?", text, re.I):
        return text
    if "?" in text:  # une seule question à la fois : la réponse en pose déjà une
        return text
    if q_count % 3 == 0 and not text.strip().endswith("?"):
        return f"{text}\n\nSouhaitez-vous en savoir plus ?"
    return text

def add_petit_rat_if_relevant(text: str, user_text: str) -> str:
    if parle_tenue(user_text) and "Petit Rat" not in text:
        text = f"{text}\n\n{PETIT_RAT_BLURB}"
    return text

def remove_ai_meta(reply: str) -> str:
    if re.search(r"\b(IA|intelligence artificielle|LLM|OpenAI|mod[eè]le de langage|API)\b", reply, re.I):
        return "Je suis Betty 😊. Je préfère vérifier pour bien vous répondre."
    return reply

WIX_BULLE = f"💡 Pour vous inscrire, rendez-vous sur la page d'inscription : [S'inscrire en ligne]({URLS['inscription']})"
def bulle_cta(text: str, user_text: str, force: bool = False) -> str:
    if force or fuzzy_has(user_text, INSCRIPTION_TERMS):
        if WIX_BULLE not in text and URLS["inscription"] not in text:
            return f"{text}\n\n{WIX_BULLE}"
    return text

# =========================
# Flask
# =========================
app = Flask(__name__, static_folder="static", template_folder="templates")
app.secret_key = os.getenv("FLASK_SECRET", "change-me-please")

@app.route("/")
def home():
    session["q_count"] = 0
    return render_template("widget.html")

def extract_user_text(payload: dict) -> str:
    for k in ("message","text","content","prompt","msg","q","question"):
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""

FICHE_EN_COURS = ("\n\nIMPORTANT : une fiche de coordonnées est déjà en cours et sera reprise juste après ta réponse par le système. "
                  "Réponds UNIQUEMENT à la question du visiteur, en une ou deux phrases. Ne demande aucune coordonnée (nom, prénom, téléphone, email), "
                  "ne parle pas de transmission ni de rappel, et ne pose pas de question.")

def call_model(user_text: str, history: list | None = None, en_fiche: bool = False) -> str:
    """Appel du modèle avec les derniers échanges, pour qu'il suive la conversation."""
    passe = [{"role": "user" if r == "u" else "assistant", "content": t[:500]} for r, t in (history or [])[-6:]]
    resp = openai.ChatCompletion.create(
        model=MODEL_ID,
        temperature=0.35,
        max_tokens=500,
        request_timeout=15,
        messages=[{"role": "system", "content": SYSTEM_PROMPT + (FICHE_EN_COURS if en_fiche else "")}, *passe,
                  {"role": "user", "content": user_text}],
    )
    return resp["choices"][0]["message"]["content"].strip()

def interrompt_fiche(t: str) -> bool:
    """Le visiteur pose une question au lieu de répondre à la fiche (nom, prénom…) : on l'écoute au lieu de la ranger comme un nom."""
    n = norm(t)
    return "?" in t or len(n.split()) > 4 or n.startswith(
        ("avez vous", "avec vous", "est ce", "quel", "quand", "comment", "combien", "peut on", "y a t il", "vous avez", "je veux", "je voudrais",
         "parle", "dis moi", "donne moi", "explique", "ou ", "pourquoi"))

QUESTION_SANS_REPONSE = ("Je vais me renseigner. Voulez-vous laisser un message pour qu’on vous rappelle ? "
                         "Vous pouvez aussi écrire à contactdelphineletort@gmail.com ou appeler le 06 63 11 15 75.")
HORS_SUJET_REPLY = ("Je suis l’assistante du centre de danse Delphine Letort : je peux vous renseigner sur les cours, "
                    "les tarifs, le planning et les inscriptions. 😊 Que souhaitez-vous savoir ?")

def sans_fausse_promesse(reply: str) -> str:
    """Le modèle ne transmet rien : on retire toute phrase qui promet un envoi (seule la fiche, avec ses 4 réponses, déclenche le mail)."""
    if "?" in reply:  # une proposition (« Souhaitez-vous que je transmette votre demande ? ») : on n'y touche pas, on couperait le sens
        return reply
    phrases = re.split(r"(?<=[.!])\s+", reply)
    gardees = [p for p in phrases if not re.search(r"transmett|transmis|je note votre|je vais informer|je préviens", norm(p) and p.lower()) or "?" in p]
    return " ".join(gardees).strip() or reply

def avec_reprise(reply: str, reprise):
    """Réponse normale ; si une fiche était en cours, on la reprend là où elle s'est arrêtée."""
    if not isinstance(reprise, dict) or not reprise.get("step"):
        return jsonify({"reply": reply})
    i = int(reprise["step"]) - 1
    if norm(LEAD_QUESTIONS[i]) in norm(reply):  # le modèle vient déjà de reposer cette question
        return jsonify({"reply": reply, "lead": reprise})
    return jsonify({"reply": f"{reply}\n\nPour votre demande, je reprends : {LEAD_QUESTIONS[i]}", "lead": reprise})

def contexte_visiteur(history) -> str:
    """Ses derniers messages (hors fiche de coordonnées) : de quoi rappeler avec du contexte."""
    vus = [t for r, t in clean_messages(history) if r == "u" and len(t.split()) >= 3]  # phrases, pas les nom/prénom/téléphone de la fiche
    return "\n".join(f"- {t[:200]}" for t in vus[-5:])

def dernier_bot_propose_essai(history) -> bool:
    """Betty vient de proposer un cours d'essai (question) : un « oui » doit lancer la fiche, pas renvoyer à la page d'inscription."""
    bots = [t for r, t in clean_messages(history) if r == "b"][-2:]
    return any("?" in t and "essai" in norm(t) for t in bots)

def question_sur_essai(t: str) -> bool:
    """« combien de cours d'essai ? », « c'est gratuit l'essai ? » : une question, pas une demande."""
    return "?" in t or bool(re.search(r"\b(gratuit\w*|combien|tarif\w*|prix|cout\w*|quand|comment|pourquoi)\b", norm(t)))

def dernier_bot_propose_transmettre(history) -> bool:
    """Betty vient de demander « Souhaitez-vous que je transmette votre demande / que Delphine vous rappelle ? » : un « oui » lance la fiche."""
    bots = [t for r, t in clean_messages(history) if r == "b"][-1:]
    return any("?" in t and re.search(r"transmett|rappel", norm(t)) for t in bots)

def demande_essai(t: str) -> bool:
    """« je voudrais un cours d'essai », « je veu bien un cours d essaye » : demande directe, même sans proposition préalable."""
    return dit_essai(t) and not question_sur_essai(t) and bool(re.search(r"\b(ve\w*|voudr\w*|souhait\w*|aimer\w*|reserv\w*|prendre|essay\w*|inscri\w*)\b", norm(t)))

def lead_json(reply: str, lead):
    """Réponse JSON d'un tour de fiche ; renvoie aussi les coordonnées au widget pour qu'il les garde."""
    out = {"reply": reply, "lead": lead}
    if isinstance(lead, dict) and lead.get("contact"):
        out["contact"] = lead["contact"]
    return jsonify(out)

@app.route("/chat", methods=["POST"])
def chat():
    try:
        data = request.get_json(force=True) or {}
        user_text = extract_user_text(data)
        if not user_text:
            return jsonify({"error":"Message manquant"}), 400

        # Parcours « rappel par un humain » en cours : on continue sans appeler le modèle
        lead = data.get("lead")
        contact = valid_contact(data.get("contact"))  # coordonnées déjà données dans cette conversation
        if isinstance(lead, dict) and lead.get("ask") == "essai":
            if is_oui(user_text):  # oui au cours d'essai -> on prend les coordonnées
                reply, lead = lead_flow("", {"step": 0, "objet": "Demande de cours d’essai", "quoi": "demande de cours d’essai", "contexte": contexte_visiteur(data.get("history"))}, contact)
                return lead_json(reply, lead)
            if is_non(user_text):
                return jsonify({"reply": "D’accord ! Puis-je faire autre chose pour vous ?", "lead": {"ask": "fin", "prenom": ""}})
            lead = None  # autre question : on la traite normalement
        elif isinstance(lead, dict) and lead.get("ask") == "idee":
            if is_oui(user_text):
                reply, lead = lead_flow("", {"step": 0, "objet": "Suggestion : cours de classique pour adultes", "quoi": "suggestion", "contexte": contexte_visiteur(data.get("history"))}, contact)
                return lead_json(reply, lead)
            if is_non(user_text):
                adultes = cours_au_planning("adulte")
                liste = ("Voici les cours adultes au planning :\n" + "\n".join(adultes) + "\n\n") if adultes else ""
                return jsonify({"reply": f"{liste}Pour voir s’il reste de la place : [Faire une pré-inscription]({URLS['inscription']})", "lead": None})
            lead = None
        elif isinstance(lead, dict) and lead.get("ask") == "rappel":
            if is_oui(user_text):
                reply, lead = lead_flow("", {"step": 0, "quoi": "demande de rappel", "objet": "Question sans réponse",
                                             "question": lead.get("question", "")}, contact)
                return lead_json(reply, lead)
            if is_non(user_text):
                return jsonify({"reply": "D’accord ! Puis-je vous aider sur autre chose ?", "lead": {"ask": "fin", "prenom": ""}})
            lead = None  # autre question : on la traite normalement
        elif isinstance(lead, dict) and lead.get("ask") == "fin":
            if is_non(user_text):
                p = lead.get("prenom", "")
                return jsonify({"reply": "Ravi d’avoir pu vous rendre service, à bientôt" + (f" {p}" if p else "") + " !", "lead": None})
            lead = None
        reprise = None
        if not isinstance(lead, dict) and ((is_oui(user_text) or (dit_essai(user_text) and not question_sur_essai(user_text))) and dernier_bot_propose_essai(data.get("history")) or demande_essai(user_text)):
            reply, lead = lead_flow("", {"step": 0, "objet": "Demande de cours d’essai", "quoi": "demande de cours d’essai",
                                         "contexte": contexte_visiteur(data.get("history"))}, contact)
            return lead_json(reply, lead)
        if not isinstance(lead, dict) and is_oui(user_text) and dernier_bot_propose_transmettre(data.get("history")):
            reply, lead = lead_flow("", {"step": 0, "objet": "Demande de rappel", "quoi": "demande de rappel",
                                         "contexte": contexte_visiteur(data.get("history"))}, contact)
            return lead_json(reply, lead)
        if isinstance(lead, dict) and lead.get("step") and interrompt_fiche(user_text):
            reprise, lead = lead, None  # une vraie question en pleine fiche : on y répond, puis on reprend la fiche
        if isinstance(lead, dict):
            reply, lead = lead_flow(user_text, lead)
            return lead_json(reply, lead)
        if wants_human(user_text):
            reply, lead = lead_flow("", {"step": 0, "quoi": "demande de rappel"}, contact)
            return lead_json(reply if contact else f"{CONTACT_HUMAIN}\n\n{reply}", lead)

        # compteur questions → sert aux relances/nudges
        q = int(session.get("q_count", 0)) + 1
        session["q_count"] = q

        # 0) Réponses rapides (mots courts, typos, synonymes) — inclut K-Pop
        demande_prix = any(w in norm(user_text) for w in ("tarif", "prix", "cout")) or proche(user_text, ["tarif", "tarifs", "prix", "cout", "coute"], 0.8)  # « prix … le lundi » : on donne les tarifs
        derniers_bot = [t for r, t in clean_messages(data.get("history")) if r == "b"]
        en_reponse = bool(derniers_bot) and "?" in derniers_bot[-1] and len(user_text.split()) <= 3
        reply = (None if demande_prix else planning_du_jour(norm(user_text))) or quick_course_answer(user_text, en_reponse)
        if reply == CONTEMPORAIN_REPLY:
            return jsonify({"reply": reply, "lead": {"ask": "essai"}})
        if reply == CLASSIQUE_ADULTES_REPLY:
            return jsonify({"reply": reply, "lead": {"ask": "idee"}})

        # 0.b) Promo septembre — insertion proactive même si quick_course_answer a répondu
        if promo_septembre_active() and wants_offer(user_text):
            if reply:
                if PROMO_MSG not in reply:
                    reply = f"{PROMO_MSG}\n\n{reply}"
            else:
                reply = PROMO_MSG

        if reply is None:
            # 1) Réponse modèle
            reply = call_model(user_text, clean_messages(data.get("history")), en_fiche=bool(reprise))
            if "[[HORS_SUJET]]" in reply:  # sans rapport avec le centre : on le dit poliment
                return avec_reprise(HORS_SUJET_REPLY, reprise)
            if "[[HUMAN]]" in reply and reprise:  # en pleine fiche : on le dit et on reprend la fiche
                return avec_reprise("Je n’ai pas cette information : Delphine pourra vous répondre.", reprise)
            if "[[HUMAN]]" in reply:  # le centre ne sait pas → on propose (sans l'imposer) de transmettre la question
                return jsonify({"reply": QUESTION_SANS_REPONSE, "lead": {"ask": "rappel", "question": user_text[:300]}})
            reply = remove_ai_meta(reply)
            reply = sans_fausse_promesse(reply)

            # 1.b) Promo septembre — post-traitement si pas déjà présente
            if promo_septembre_active() and wants_offer(user_text) and PROMO_MSG not in reply:
                reply = f"{PROMO_MSG}\n\n{reply}"

        # 2) Petit Rat si on parle tenues/chaussures/boutique
        reply = add_petit_rat_if_relevant(reply, user_text)

        # 3) Lien contextuel (si aucun lien et intention détectée)
        if not re.search(r"\]\(https?://", reply):
            anchor_url = choose_link(user_text)
            if anchor_url:
                anchor, url = anchor_url
                reply = f"{reply}\n\n[{anchor}]({url})"

        # 4) Un seul lien max
        reply = first_clickable_link_only(reply)

        # 5) Relance non systématique
        reply = add_more_prompt(reply, q)

        # 6) Bulle Wix (immédiate si inscription; rappel toutes les 2 questions)
        reply = bulle_cta(reply, user_text, force=fuzzy_has(user_text, INSCRIPTION_TERMS))
        if q % 2 == 0 and "?" not in reply:  # pas de bandeau en plus quand Betty pose déjà une question
            reply = bulle_cta(reply, user_text, force=True)

        return avec_reprise(reply, reprise)
    except Exception as e:  # ex. modèle trop lent : on renvoie vers un humain plutôt qu'une erreur
        print("chat error:", e, flush=True)
        return jsonify({"reply": f"Désolée, je n’arrive pas à répondre pour le moment. {CONTACT_HUMAIN}"})

# =========================
# Conversation complète -> mail à TRANSCRIPT_TO (variable Vercel ; rien n'est envoyé si elle est vide)
# =========================
TOPICS = [
    ("Tarifs", ("tarif", "prix", "cout", "combien")),
    ("Planning / horaires", tuple(JOURS) + ("planning", "horaire", "heure")),
    ("Inscription / pré-inscription", ("inscri",)),
    ("Cours d’essai", ("essai",)),
    ("Classique", ("classique", "clasique")),
    ("Contemporain", ("contemp",)),
    ("Jazz / Street / K-Pop", ("jazz", "street", "kpop", "k pop")),
    ("Tenues / boutique", ("tenue", "chausson", "justaucorps", "petit rat")),
    ("Contact / rappel", ("humain", "rappel", "contact", "parler")),
]
MAX_MSG, MAX_CHARS = 60, 1500

def clean_messages(raw) -> list[tuple[str, str]]:
    out = []
    for m in (raw if isinstance(raw, list) else [])[:MAX_MSG]:
        if isinstance(m, dict) and m.get("r") in ("u", "b") and isinstance(m.get("t"), str) and m["t"].strip():
            out.append((m["r"], m["t"].strip()[:MAX_CHARS]))
    return out

def summarize_conversation(msgs: list[tuple[str, str]], reason: str) -> str:
    """Résumé scripté (sans appel au modèle) : sujets, coordonnées laissées, question sans réponse."""
    visiteur = [t for r, t in msgs if r == "u"]
    lignes, coords, reponses_fiche = [], {}, set()
    for i, (r, t) in enumerate(msgs[:-1]):  # une question de la fiche suivie de la réponse du visiteur
        if r == "b":
            # questions de la fiche + relances « numéro trop court / email incomplet » (la dernière réponse compte)
            for q, cle in list(zip(LEAD_QUESTIONS, LEAD_KEYS)) + [("Ce numéro semble", "telephone"), ("Cette adresse email semble", "email")]:
                if (t.endswith(q) or t.startswith(q)) and msgs[i + 1][0] == "u":
                    coords[cle] = msgs[i + 1][1]
                    reponses_fiche.add(i + 1)
    # sujets : seulement les vraies questions, pas les réponses à la fiche de coordonnées
    questions = norm(" ".join(t for i, (r, t) in enumerate(msgs) if r == "u" and i not in reponses_fiche))
    sujets = [nom for nom, mots in TOPICS if any(w in questions for w in mots)] or ["Autre"]
    lignes += [f"Sujets : {', '.join(sujets)}", f"Messages du visiteur : {len(visiteur)}"]
    transmis = [t for r, t in msgs if r == "b" and "est bien transmise" in t]
    if transmis:
        lignes.append("Demande transmise à Delphine : oui (" + ("suggestion" if "suggestion" in transmis[-1] else
                      "cours d’essai" if "essai" in transmis[-1] else "rappel") + ")")
    elif coords:
        lignes.append("Coordonnées commencées mais demande non transmise")
    if coords:
        lignes.append("Coordonnées : " + " / ".join(f"{k} {coords[k]}" for k in LEAD_KEYS if k in coords))
    for i, (r, t) in enumerate(msgs):
        if r == "b" and "Je vais me renseigner" in t and i > 0 and msgs[i - 1][0] == "u":
            lignes.append("Question sans réponse de Betty : " + msgs[i - 1][1])
    lignes.append("Fin détectée : " + {"fin": "Betty a pris congé", "inactif": "visiteur inactif", "page": "page fermée"}.get(reason, reason))
    return "\n".join(lignes)

@app.route("/transcript", methods=["POST"])
def transcript():
    to = os.getenv("TRANSCRIPT_TO", "")
    data = request.get_json(force=True, silent=True) or {}
    msgs = clean_messages(data.get("messages"))
    if not to or not any(r == "u" for r, _ in msgs) or not any(r == "b" for r, _ in msgs):
        return "", 204
    reason = str(data.get("reason", ""))[:20]
    resume = summarize_conversation(msgs, reason)
    corps = resume + "\n\n----- Conversation -----\n" + "\n".join(("Visiteur : " if r == "u" else "Betty : ") + t for r, t in msgs)
    premier = next(t for r, t in msgs if r == "u")
    mailgun_send(to, f"Betty — conversation : {premier[:60]}", corps)
    return "", 204

@app.route("/healthz")
def healthz():
    return "OK", 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))
