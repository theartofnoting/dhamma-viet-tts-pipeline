#!/usr/bin/env python3
"""Build CIT Voice Studio-compatible Pāli/Burmese pronunciation dictionary CSV.

Reads all `*_viet.txt` discourse and practice transcripts from a target
`dhamma_content` checkout, merges high-priority hand-curated overrides
(`CURATED`) with deterministic Pāli-to-Vietnamese syllable conversion for any
unseen diacritic tokens, and writes `<Từ gốc,Cách đọc,Phân biệt hoa thường>`.
"""

from __future__ import annotations

import argparse
import csv
import os
import pathlib
import re
import unicodedata
from typing import List, Tuple

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_CSV_OUT = SCRIPT_DIR / "pali_viet_tts_dictionary.csv"

MAX_WORD_LEN = 64
MAX_READING_LEN = 200
MAX_ENTRIES = 2000

# 1. Hand-curated multi-word & exact overrides (highest priority)
# Format: (word, reading, match_case_bool)
CURATED: List[Tuple[str, str, bool]] = [
    # --- 1.004 Liturgical Chants & Key Terms ---
    ("Buddhaṃ dhammañca saṅghañca vippasannena cetasā", "Bút đăm đăm măn cha săng găn cha víp pa săn nê na chê ta sa", False),
    ("Dutiyampi buddhaṃ saraṇaṃ gacchāmi", "Đu ti yăm pi bút đăm sa ra năm gát cha mi", False),
    ("Dutiyampi dhammaṃ saraṇaṃ gacchāmi", "Đu ti yăm pi đăm măm sa ra năm gát cha mi", False),
    ("Dutiyampi saṅghaṃ saraṇaṃ gacchāmi", "Đu ti yăm pi săng găm sa ra năm gát cha mi", False),
    ("Tisaraṇa-gamanaṃ paripuṇṇaṃ", "Ti sa ra na ga ma năm pa ri pún năm", False),
    ("pāṇātipātā veramaṇī sikkhāpadaṃ samādiyāmi", "pa na ti pa ta vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Adinnādānā veramaṇī sikkhāpadaṃ samādiyāmi", "A đin na đa na vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Abrahmacariyā veramaṇī sikkhāpadaṃ samādiyāmi", "Áp ba ra ma cha ri ya vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Musāvādā veramaṇī sikkhāpadaṃ samādiyāmi", "Mu sa va đa vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Surā-meraya-majja-pamāda-ṭṭhānā", "Su ra mê ra ya mát gia pa ma đa tha na", False),
    ("Vikāla-bhojanā veramaṇī sikkhāpadaṃ samādiyāmi", "Vi ca la bô gia na vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Uccāsayana-mahāsayana veramaṇī sikkhāpadaṃ samādiyāmi", "Út cha sa ya na, ma ha sa ya na, vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Nacca-gīta-vādita-visūka-dassanā", "Nát cha ghi ta, va đi ta, vi su ca đát sa na", False),
    ("mālā-gandha-vilepana-dhāraṇa-maṇḍana-vibhūsaṇa-ṭṭhānā", "ma la găn đa, vi lê pa na đa ra na, măn đa na vi bu sa na tha na", False),
    ("veramaṇī sikkhāpadaṃ samādiyāmi", "vê ra ma ni sích kha pa đăm sa ma đi ya mi", False),
    ("Tisaraṇena saha aṭṭhaṅga-samannāgataṃ", "Ti sa ra nê na sa ha át thăng ga sa măn na ga tăm", False),
    ("uposatha-sīlaṃ dhammaṃ sādhukaṃ katvā", "u pô sa tha si lăm đăm măm sa đu căng cát va", False),
    ("appamādena sampādetha", "áp pa ma đê na săm pa đê tha", False),
    ("Mettā-kammaṭṭhāna", "Mét ta căm mát tha na", False),
    ("yoniso manasikāra", "yô ni sô ma na si ca ra", False),
    ("Vayadhammā saṅkhārā appamādena sampādetha", "Va ya đăm ma săng kha ra áp pa ma đê na săm pa đê tha", False),
    ("Ovāda Kathā", "Ô va đa ca tha", False),
    ("Pacchima Ovāda", "Pát chi ma ô va đa", False),

    # --- 1.001 & 1.002 Burmese / Monastic Proper Nouns & Loanwords ---
    ("Shwe Nat Taung", "Suê Nát Toong", False),
    ("Peint-Nè-Kwin", "Pên Nè Quin", False),
    ("Pe-ne-khwin", "Pê nê khuyn", False),
    ("Pe-ne-kwin", "Pê nê quin", False),
    ("Peint-net-wine", "Pên nét oai", False),
    ("Kyaet-Pyin", "Chét Pin", False),
    ("Kyin-san-nay-rit", "Chin san nê rít", False),
    ("Kyin-san-nay", "Chin san nê", False),
    ("Taunggyi-pan", "Toong chi pan", False),
    ("Taungpaw", "Toong po", False),
    ("svaṃ hlaṃ myui", "xuăn lăm miu", False),
    ("svaṃ hlaṃ", "xuăn lăm", False),
    ("The-nan-kyun", "Thê nan chun", False),
    ("Hpaw-htwet", "Pho thuét", False),
    ("Hsawn-nawn", "Xon non", False),
    ("Sāsanaṁrakkha", "Sa sa năm rắc kha", False),
    ("Maṇisīpimin", "Ma ni si pi min", False),
    ("dhammāy-sāla", "đăm mê sa la", False),
    ("Tūmaung Taik", "Tu mong Téc", False),
    ("Tūmaung", "Tu mong", False),
    ("Yeikthā", "Dêch tha", False),
    ("Yeiktha", "Dêch tha", False),
    ("Sayadawgyi", "Sa da đo chi", False),
    ("Sayadawkyi", "Sa da đo ki", False),
    ("Sayadaw", "Sa da đo", False),
    ("Sayādaw", "Sa da đo", False),
    ("Saya-daw", "Sa da đo", False),
    ("Lemyethna", "Lê miết na", False),
    ("Hinthada", "Hin tha đa", False),
    ("Meiktila", "Mếch ti la", False),
    ("Amarapura", "A ma ra pu ra", False),
    ("Mandalay", "Man đa lây", False),
    ("Pakokku", "Pa cốc cu", False),
    ("Yangon", "I an gôn", False),
    ("Myanmar", "Mi an ma", False),
    ("Rakhine", "Ra khai", False),
    ("Bago", "Ba gô", False),
    ("Pegu", "Pê gu", False),
    ("Waso", "Oa sô", False),
    ("Wāsa", "Oa sa", False),
    ("Thadingyut", "Tha đin giút", False),
    ("Tazaungmon", "Ta dong môn", False),
    ("Kathina", "Ca thi na", False),
    ("Sunlun", "Sun lun", False),
    ("Shwe", "Suê", False),
    ("U-zin", "U din", False),
    ("Zayatkone", "Da yát côn", False),
    ("Zaygon", "Dây gôn", False),
    ("Thamine", "Tha mai", False),
    ("Punyaung", "Pun dong", False),
    ("Kabayan", "Ca ba dan", False),
    ("Handapari", "Han đa pa ri", False),
    ("Kassapavāṃ", "Cát sa pa oăm", False),
    ("Lhawtapin", "Lo ta pin", False),
    ("Ottiloka", "Ót ti lô ca", False),
    ("Bamayon", "Ba ma dôn", False),
    ("Kyaung", "Choong", False),
    ("Taik", "Téc", True),
    ("Kyaw", "Cho", True),
    ("Kyat", "Chát", True),
    ("Shan", "San", True),
    ("Yoma", "Dô ma", False),
    ("Ywa", "Doa", True),
    ("Pyin", "Pin", True),
    ("Swan", "Suôn", True),
    ("Kasit", "Ca sít", False),
    ("Wain", "Oai", True),
    ("Myu", "Miu", True),
    ("myui", "miu", False),
    ("Taw", "To", True),
    ("Opo", "Ô pô", True),
    ("Law", "Lo", True),
    ("nga-chaw", "nga cho", False),
    ("chin-ying", "chin din", False),
    ("gyi-nyo", "chi nhô", False),
    ("y-sơn", "i sơn", False),
    ("Bhante", "Ban tê", False),
    ("Thera", "Thê ra", False),
    ("Theruppatti", "Thê rúp pát ti", False),
    ("Arahant", "A la hán", False),
    ("Tu-đà-hān", "Tu đà hoàn", False),
    ("Covid", "Cô vít", False),
    ("email", "i meo", False),

    # --- Core & Unaccented Pāli Terms ---
    ("jināti", "di na ti", False),
    ("Udayabbaya-ñāṇa", "U đa yáp ba ya nha na", False),
    ("udayabbaya", "u đa yáp ba ya", False),
    ("Sujāta", "Su gia ta", False),
    ("Bhāsa", "Ba sa", False),
    ("Candāvatī", "Chăn đa va ti", False),
    ("Paññāvā", "Păn nha va", False),
    ("Utujāta", "U tu gia ta", False),
    ("āniyassuddha", "a ni yát sút đa", False),
    ("Ūpastita", "U pát ti ta", False),
    ("Ābā", "A ba", False),
    ("Sabbarasaṃ", "Sáp ba ra săm", False),
    ("Dhammādāsa", "Đăm ma đa sa", False),
    ("Dhamma-dāsa", "Đăm ma đa sa", False),
    ("ñāṇa", "nha na", False),
    ("Ñāṇa", "Nha na", False),
    ("Ānanda", "A năn đa", False),
    ("Sāriputta", "Sa ri pút ta", False),
    ("Moggallāna", "Mốc găn la na", False),
    ("Mālukyaputta", "Ma lúc ya pút ta", False),
    ("Māluṅkyaputta", "Ma lúng ya pút ta", False),
    ("Rāhula", "Ra hu la", False),
    ("Pāli", "Pa li", False),
    ("Pali", "Pa li", False),
    ("Abhidhamma", "A bi đăm ma", False),
    ("Dhamma", "Đăm ma", False),
    ("Vipassanā", "Vi pát sa na", False),
    ("Vipassana", "Vi pát sa na", False),
    ("Satipaṭṭhāna", "Sa ti pát tha na", False),
    ("Satipatthana", "Sa ti pát tha na", False),
    ("Kammaṭṭhāna", "Căm mát tha na", False),
    ("Kammatthana", "Căm mát tha na", False),
    ("Visuddhimagga", "Vi sút đi mắc ga", False),
    ("Aṭṭhakathā", "Át tha ca tha", False),
    ("Atthakatha", "Át tha ca tha", False),
    ("Nibbāna", "Níp ba na", False),
    ("Nibbana", "Níp ba na", False),
    ("Parinibbāna", "Pa ri níp ba na", False),
    ("Parinibbana", "Pa ri níp ba na", False),
    ("Samādhi", "Sa ma đi", False),
    ("Samadhi", "Sa ma đi", False),
    ("Samatha", "Sa ma tha", False),
    ("Saṃsāra", "Săm sa ra", False),
    ("Samsara", "Săm sa ra", False),
    ("Saṅkhāra", "Săng kha ra", False),
    ("Sankhara", "Săng kha ra", False),
    ("Paññā", "Păn nha", False),
    ("Panna", "Păn nha", False),
    ("Sīla", "Si la", False),
    ("Sila", "Si la", True),
    ("sīla", "si la", False),
    ("Sīmā", "Si ma", False),
    ("Sima", "Si ma", True),
    ("sīmā", "si ma", False),
    ("Sāsana", "Sa sa na", False),
    ("Sasana", "Sa sa na", False),
    ("Vedanā", "Vê đa na", False),
    ("Vedana", "Vê đa na", False),
    ("Khandha", "Khăn đa", False),
    ("Magga", "Mắc ga", False),
    ("Phala", "Pha la", False),
    ("maggaphala", "mắc ga pha la", False),
    ("Sotāpanna", "Sô ta păn na", False),
    ("Sotapanna", "Sô ta păn na", False),
    ("Anāgāmī", "A na ga mi", False),
    ("Anagami", "A na ga mi", False),
    ("Sakkāya-diṭṭhi", "Sắc ca da đít thi", False),
    ("Diṭṭhi", "Đít thi", False),
    ("Ditthi", "Đít thi", False),
    ("Lobha", "Lô ba", False),
    ("Dosa", "Đô sa", False),
    ("Moha", "Mô ha", False),
    ("Kilesa", "Ki lê sa", False),
    ("Nīvaraṇa", "Ni va ra na", False),
    ("Nivarana", "Ni va ra na", False),
    ("Anicca", "A ních cha", False),
    ("Dukkha", "Đúc kha", False),
    ("Anattā", "A nát ta", False),
    ("Anatta", "A nát ta", False),
    ("Pariyatti", "Pa ri yát ti", False),
    ("Paṭipatti", "Pa ti pát ti", False),
    ("Patipatti", "Pa ti pát ti", False),
    ("Paṭivedha", "Pa ti vê đa", False),
    ("Pativedha", "Pa ti vê đa", False),
    ("Paṭṭhāna", "Pát tha na", False),
    ("Patthana", "Pát tha na", False),
    ("Piṭaka", "Pi ta ca", False),
    ("Pitaka", "Pi ta ca", False),
    ("Pārājika", "Pa ra di ca", False),
    ("Parajika", "Pa ra di ca", False),
    ("Pācittiya", "Pa chít ti ya", False),
    ("Pacittiya", "Pa chít ti ya", False),
    ("Saṅghādisesa", "Săng ga đi sê sa", False),
    ("Sanghadisesa", "Săng ga đi sê sa", False),
    ("Sikkhāpada", "Sích kha pa đa", False),
    ("Sikkhapada", "Sích kha pa đa", False),
    ("Upasampadā", "U pa săm pa đa", False),
    ("Upasampada", "U pa săm pa đa", False),
    ("Uposatha", "U pô sa tha", False),
    ("Mettā", "Mét ta", False),
    ("Metta", "Mét ta", False),
    ("Byasana", "Bia sa na", False),
    ("Ratanā", "Ra ta na", False),
    ("Ratana", "Ra ta na", False),
    ("Bhikkhu", "Bích khu", False),
    ("bhikkhū", "bích khu", False),
    ("Yogī", "Yô ghi", False),
    ("Yogi", "Yô ghi", False),
    ("Ovāda", "Ô va đa", False),
    ("Ovada", "Ô va đa", False),
    ("Jhāna", "Gia na", False),
    ("Jhana", "Gia na", False),
    ("Kasiṇa", "Ca si na", False),
    ("Kasina", "Ca si na", False),
    ("Ānāpāna", "A na pa na", False),
    ("Anapana", "A na pa na", False),
    ("Adhiṭṭhāna", "A đít tha na", False),
    ("Adhitthana", "A đít tha na", False),
    ("Pīti", "Pi ti", False),
    ("Piti", "Pi ti", True),
    ("pīti", "pi ti", False),
    ("Sukha", "Su kha", False),
    ("Saddhā", "Sát đa", False),
    ("Saddha", "Sát đa", False),
    ("Vīriya", "Vi ri a", False),
    ("Viriya", "Vi ri a", False),
    ("Hiri", "Hi ri", False),
    ("Ottappa", "Ót táp pa", False),
    ("Santi", "San ti", False),
    ("Māna", "Ma na", False),
    ("Vicikicchā", "Vi chi kích cha", False),
    ("Vicikiccha", "Vi chi kích cha", False),
    ("Brahmavihāra", "Bơ ra ma vi ha ra", False),
    ("Brahmavihara", "Bơ ra ma vi ha ra", False),
    ("Kalyāṇamitta", "Can ya na mít ta", False),
    ("Kalyanamitta", "Can ya na mít ta", False),
    ("Agati", "A ga ti", False),
    ("Cetanā", "Chê ta na", False),
    ("Cetana", "Chê ta na", False),
    ("Nimitta", "Ni mít ta", False),
    ("Sādhu", "Sa đu", False),
    ("Sadhu", "Sa đu", False),
    ("Anumodanā", "A nu mô đa na", False),
    ("Anumodana", "A nu mô đa na", False),
    ("Ogha", "Ô ga", False),
    ("Arahaṃ", "A ra hăm", False),
    ("Araham", "A ra hăm", False),
    ("Sammāsambuddha", "Săm ma săm bút đa", False),
    ("Bhagavā", "Ba ga va", False),
    ("Apāya", "A pa ya", False),
    ("Apaya", "A pa ya", False),
    ("Puthujjana", "Pu thút gia na", False),
    ("Ajjhatta", "Ắt giát ta", False),
    ("Bahiddha", "Ba hít đa", False),
    ("Ārammaṇa", "A răm ma na", False),
    ("Arammana", "A răm ma na", False),
    ("Taṇhakkhaya", "Tăn hắc kha ya", False),
    ("Nayakathā", "Na ya ca tha", False),
    ("Nayakatha", "Na ya ca tha", False),
    ("Nibbidā", "Níp bi đa", False),
    ("Nibbida", "Níp bi đa", False),
    ("Lakkhaṇūpanijjhāna", "Lắc kha nu pa nít gia na", False),
    ("Lakkhanupanijjhana", "Lắc kha nu pa nít gia na", False),
    ("Khaṇika", "Kha ni ca", False),
    ("Khanika", "Kha ni ca", False),
    ("Bhāvanā", "Ba va na", False),
    ("Bhavana", "Ba va na", False),
    ("Cintāmaya", "Chin ta ma ya", False),
    ("Cintamaya", "Chin ta ma ya", False),
    ("Iddhipāda", "Ít đi pa đa", False),
    ("Iddhipada", "Ít đi pa đa", False),
    ("Vipallāsa", "Vi păn la sa", False),
    ("Vipallasa", "Vi păn la sa", False),
    ("Paññatti", "Păn nhát ti", False),
    ("Pannatti", "Păn nhát ti", False),
    ("Paramattha", "Pa ra mát tha", False),
    ("Cittavisuddhi", "Chít ta vi sút đi", False),
    ("cittavisuddhi", "chít ta vi sút đi", False),
    ("visuddhi", "vi sút đi", False),
    ("kukkucca", "cúc cút cha", False),
    ("kusala", "cu sa la", False),
    ("akusala", "a cu sa la", False),
    ("kāmaguṇa", "ca ma gu na", False),
    ("kamma", "căm ma", False),
    ("dhura", "đu ra", False),
    ("paratta", "pa rát ta", False),
    ("passaddhi", "pát sát đi", False),
    ("pindapāta", "pin đa pa ta", False),
    ("sabhāva", "sa ba va", False),
    ("lakkhana", "lắc kha na", False),
    ("yojana", "yô gia na", False),
    ("vatta", "vát ta", False),
    ("cetasā", "chê ta sa", False),
    ("vippasannena", "víp pa săn nê na", False),
    ("buddhaṃ", "bút đăm", False),
    ("buddhaṁ", "bút đăm", False),
    ("dhammaṃ", "đăm măm", False),
    ("dhammaṁ", "đăm măm", False),
    ("dhammañca", "đăm măn cha", False),
    ("saṅghaṃ", "săng găm", False),
    ("saṅghaṁ", "săng găm", False),
    ("saṅghañca", "săng găn cha", False),
    ("saraṇaṃ", "sa ra năm", False),
    ("saraṇaṁ", "sa ra năm", False),
    ("gacchāmi", "gát cha mi", False),
    ("dutiyampi", "đu ti dăm pi", False),
    ("paripuṇṇaṃ", "pa ri pún năm", False),
    ("pāṇātipātā", "pa na ti pa ta", False),
    ("veramaṇī", "vê ra ma ni", False),
    ("sikkhāpadaṃ", "sích kha pa đăm", False),
    ("sikkhāpadaṁ", "sích kha pa đăm", False),
    ("samādiyāmi", "sa ma đi ya mi", False),
    ("adinnādānā", "a đin na đa na", False),
    ("abrahmacariyā", "áp ba ra ma cha ri ya", False),
    ("musāvādā", "mu sa va đa", False),
    ("surā", "su ra", False),
    ("meraya", "mê ra ya", False),
    ("majja", "mát gia", False),
    ("pamāda", "pa ma đa", False),
    ("ṭṭhānā", "tha na", False),
    ("vikāla", "vi ca la", False),
    ("bhojanā", "bô gia na", False),
    ("nacca", "nát cha", False),
    ("gīta", "ghi ta", False),
    ("vādita", "va đi ta", False),
    ("visūka", "vi su ca", False),
    ("dassanā", "đát sa na", False),
    ("mālā", "ma la", False),
    ("gandha", "găn đa", False),
    ("vilepana", "vi lê pa na", False),
    ("dhāraṇa", "đa ra na", False),
    ("maṇḍana", "măn đa na", False),
    ("vibhūsaṇa", "vi bu sa na", False),
    ("uccāsayana", "út cha sa ya na", False),
    ("mahāsayana", "ma ha sa ya na", False),
    ("tisaraṇena", "ti sa ra nê na", False),
    ("saha", "sa ha", False),
    ("aṭṭhaṅga", "át thăng ga", False),
    ("samannāgataṃ", "sa măn na ga tăm", False),
    ("samannāgataṁ", "sa măn na ga tăm", False),
    ("sādhukaṃ", "sa đu căng", False),
    ("katvā", "cát va", False),
    ("appamādena", "áp pa ma đê na", False),
    ("sampādetha", "săm pa đê tha", False),

    # --- 1.001 & 1.002 ASCII Pali & Diphthong Overrides ---
    ("citta-visuddhi", "Chít ta vi sút đi", False),
    ("citta", "chít ta", False),
    ("brahma-cariyā", "Ba ra ma cha ri ya", False),
    ("brahma-cariya", "Ba ra ma cha ri ya", False),
    ("brahma", "ba ra ma", False),
    ("Buddha-sāsana", "Bút đa sa sa na", False),
    ("Buddha", "Bút đa", False),
    ("Candiya", "Chăn đi ya", False),
    ("A-riya", "A ri ya", False),
    ("Ariya", "A ri ya", False),
    ("dhammarasa", "đăm ma ra sa", False),
    ("dhammaraso", "đăm ma ra sô", False),
    ("Saṁyutta", "Săm yút ta", False),
    ("Saṃyutta", "Săm yút ta", False),
]

VOWELS = set("aeiouāīū")
PALI_CHARS = set("āīūṅñṭḍṇḷṃṁĀĪŪṄÑṬḌṆḶṂṀ")
PALI_TOKEN_RE = re.compile(
    r"[A-Za-zÀ-ỹāīūṅñṭḍṇḷṃṁĀĪŪṄÑṬḌṆḶṂṀ']+(?:-[A-Za-zÀ-ỹāīūṅñṭḍṇḷṃṁĀĪŪṄÑṬḌṆḶṂṀ']+)*"
)


def normalize_pali_chars(word: str) -> str:
    return word.lower().replace("ṁ", "ṃ").replace("'", "")


def pali_to_viet_syllables(word: str) -> str:
    """Deterministic rule-based Pāli -> Vietnamese phonetic converter."""
    w = normalize_pali_chars(word)
    if not w:
        return ""
    n = len(w)
    v_spans = [idx for idx, ch in enumerate(w) if ch in VOWELS]
    if not v_spans:
        return w

    syllables: List[Tuple[str, str, str]] = []
    pos = 0
    for s_idx, v_pos in enumerate(v_spans):
        onset_raw = w[pos:v_pos]
        vowel = w[v_pos]
        next_v = v_spans[s_idx + 1] if s_idx + 1 < len(v_spans) else n
        after_raw = w[v_pos + 1 : next_v]
        if next_v == n:
            coda = after_raw
            pos = n
        elif after_raw in (
            "",
            "kh",
            "gh",
            "ch",
            "jh",
            "ṭh",
            "ḍh",
            "th",
            "dh",
            "ph",
            "bh",
            "br",
            "tr",
            "dv",
            "sv",
            "vy",
            "by",
            "hy",
            "ky",
            "ly",
        ) or len(after_raw) == 1:
            coda = ""
            pos = v_pos + 1
        elif after_raw[0] in ("ṃ", "ṅ", "ñ", "n", "m", "ṇ"):
            coda = after_raw[0]
            pos = v_pos + 2
        elif after_raw.startswith(("ṭṭh", "cch", "jjh", "ddh", "kkh", "tth", "pph", "bbh", "ggh")):
            coda = after_raw[0]
            pos = v_pos + 2
        else:
            coda = after_raw[0]
            pos = v_pos + 2
        syllables.append((onset_raw, vowel, coda))

    def map_onset(on: str, v: str) -> str:
        if not on:
            return ""
        special = {
            "br": "bơ r",
            "sv": "s",
            "dv": "đơ v",
            "vy": "vi ",
            "by": "bi ",
            "hy": "hi ",
            "ky": "ki ",
            "ly": "li ",
            "tr": "tr",
            "h": "h",
            "ṅ": "ng",
        }
        if on in special:
            return special[on]
        if on in ("c", "cc", "ch", "cch"):
            return "ch"
        if on in ("j", "jh", "jjh"):
            return "gi"
        if on in ("ñ", "ññ"):
            return "nh"
        if on in ("d", "dh", "ḍ", "ḍh", "ddh"):
            return "đ"
        if on in ("t", "ṭ", "tt"):
            return "t"
        if on in ("th", "ṭh", "ṭṭh", "tth"):
            return "th"
        if on in ("k", "kk"):
            return "k" if v in ("e", "i", "ī") else "c"
        if on in ("kh", "kkh"):
            return "kh"
        if on in ("g", "gg", "gh", "ggh"):
            return "gh" if v in ("e", "i", "ī") else "g"
        if on in ("p", "pp"):
            return "p"
        if on in ("ph", "pph"):
            return "ph"
        if on in ("b", "bh", "bbh"):
            return "b"
        if on in ("n", "ṇ", "nn", "ṇṇ"):
            return "n"
        if on in ("m", "mm"):
            return "m"
        if on in ("l", "ḷ", "ll"):
            return "l"
        if on in ("r", "rr"):
            return "r"
        if on in ("s", "ss"):
            return "s"
        if on in ("v", "vv"):
            return "v"
        if on in ("y", "yy"):
            return "y"
        return on

    def map_vowel_coda(v: str, coda: str, on_viet: str) -> str:
        base_v = {"a": "a", "ā": "a", "i": "i", "ī": "i", "u": "u", "ū": "u", "e": "ê", "o": "ô"}[v]
        if not coda:
            if on_viet == "gi" and base_v == "i":
                return "i"
            return base_v
        c = coda[0]
        if c in ("ṃ", "m"):
            return {"a": "ăm", "ā": "ăm", "i": "im", "ī": "im", "u": "um", "ū": "um"}.get(v, base_v + "m")
        if c == "ṅ":
            return {"a": "ăng", "ā": "ăng", "i": "inh", "ī": "inh", "u": "ung", "ū": "ung"}.get(v, base_v + "ng")
        if c == "ñ":
            return {"a": "ăn", "ā": "ăn", "i": "inh", "ī": "inh", "u": "un", "ū": "un"}.get(v, base_v + "n")
        if c in ("n", "ṇ"):
            return {"a": "ăn", "ā": "ăn", "i": "in", "ī": "in", "u": "un", "ū": "un"}.get(v, base_v + "n")
        if c in ("t", "ṭ", "d", "ḍ"):
            return {"a": "át", "ā": "át", "i": "ít", "ī": "ít", "u": "út", "ū": "út", "e": "ết"}.get(v, "ốt")
        if c in ("p", "b"):
            return {"a": "ắp", "ā": "ắp", "i": "íp", "ī": "íp", "u": "úp", "ū": "úp", "e": "ếp"}.get(v, "ốp")
        if c in ("k", "g"):
            return {"a": "ắc", "ā": "ắc", "i": "ích", "ī": "ích", "u": "úc", "ū": "úc", "e": "ếch"}.get(v, "ốc")
        if c == "c":
            return {"a": "ách", "ā": "ách", "i": "ích", "ī": "ích", "u": "út", "ū": "út"}.get(v, "ết")
        if c == "s":
            return {"a": "át", "ā": "át", "i": "ít", "ī": "ít", "u": "út", "ū": "út", "e": "ết", "o": "ốt"}[v]
        if c == "l":
            return {"a": "an", "ā": "an", "i": "in", "ī": "in", "u": "un", "ū": "un", "e": "ên", "o": "ôn"}[v]
        if c == "y":
            return {"a": "ay", "ā": "ay", "i": "i", "ī": "i", "u": "ui", "ū": "ui", "e": "ây", "o": "ôi"}[v]
        if c == "v":
            return {"a": "ao", "ā": "ao", "i": "iu", "ī": "iu", "u": "u", "ū": "u", "e": "êu", "o": "ô"}[v]
        if c == "j":
            return {"a": "át", "ā": "át", "i": "ít", "ī": "ít", "u": "út", "ū": "út", "e": "ết", "o": "ốt"}[v]
        return base_v

    out: List[str] = []
    for on, v, coda in syllables:
        on_v = map_onset(on, v)
        rh = map_vowel_coda(v, coda, on_v)
        if on_v == "gi" and rh == "i":
            syl = "di"
        elif on_v == "gi" and rh.startswith("i"):
            syl = "gi" + rh[1:]
        elif on_v == "gi" and rh.startswith("u"):
            syl = "giu" if rh == "u" else "gi" + rh
        elif on_v == "y" and rh not in ("a", "ô", "u", "ăm", "át", "ăn"):
            syl = "i " + rh if not rh.startswith("i") else rh
        else:
            syl = on_v + rh
        out.append(syl.strip())
    return " ".join(out)


def collect_pali_subparts(content_repo: pathlib.Path) -> set[str]:
    text_dir = content_repo / "public" / "assets" / "discourses" / "text"
    practice_dir = content_repo / "public" / "assets" / "practice"
    subparts: set[str] = set()
    files = list(sorted(text_dir.rglob("*_viet.txt"))) + list(sorted(practice_dir.rglob("*_viet.txt")))
    if not files:
        raise FileNotFoundError(f"No *_viet.txt transcripts found under {content_repo}/public/assets")
    for vf in files:
        txt = vf.read_text(encoding="utf-8")
        for m in PALI_TOKEN_RE.finditer(txt):
            tok = m.group(0).strip("'")
            if any(c in PALI_CHARS for c in tok):
                for part in tok.split("-"):
                    if any(c in PALI_CHARS for c in part):
                        subparts.add(part.lower())
    return subparts


def build_dictionary(content_repo: pathlib.Path, output_csv: pathlib.Path) -> Tuple[int, int]:
    subparts = collect_pali_subparts(content_repo)
    entries: List[Tuple[str, str, str]] = []
    seen_exact: set[str] = set()
    seen_folded: set[str] = set()

    def add_entry(word: str, reading: str, match_case: bool) -> None:
        w = unicodedata.normalize("NFC", word.strip())
        r = " ".join(unicodedata.normalize("NFC", reading).split())
        if not (1 <= len(w) <= MAX_WORD_LEN):
            raise ValueError(f"Word exceeds {MAX_WORD_LEN} chars ({len(w)}): {w}")
        if not (1 <= len(r) <= MAX_READING_LEN):
            raise ValueError(f"Reading exceeds {MAX_READING_LEN} chars ({len(r)}): {r}")
        folded = w.lower()
        if match_case:
            if w in seen_exact or folded in seen_folded:
                return
            seen_exact.add(w)
        else:
            if folded in seen_exact or folded in seen_folded or any(x.lower() == folded for x in seen_exact):
                return
            seen_folded.add(folded)
        entries.append((w, r, "có" if match_case else "không"))

    for w, r, mc in CURATED:
        add_entry(w, r, mc)

    content_csv = content_repo / "training" / "pali_viet_tts_dictionary.csv"
    if content_csv.is_file():
        with content_csv.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                w = (row.get("Từ gốc") or "").strip()
                r = (row.get("Cách đọc") or "").strip()
                raw_case = (row.get("Phân biệt hoa thường") or "không").strip().lower()
                if not w or not r:
                    continue
                if len(w) > MAX_WORD_LEN or len(r) > MAX_READING_LEN:
                    continue
                add_entry(w, r, raw_case in ("có", "co", "true", "1", "yes"))

    for sp in sorted(subparts):
        if sp in seen_folded or any(x.lower() == sp for x in seen_exact):
            continue
        add_entry(sp, pali_to_viet_syllables(sp), False)

    if len(entries) > MAX_ENTRIES:
        raise ValueError(f"Dictionary entry count {len(entries)} exceeds CIT Voice Studio limit {MAX_ENTRIES}")

    entries.sort(key=lambda row: (-len(row[0]), row[0].lower()))
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["Từ gốc", "Cách đọc", "Phân biệt hoa thường"])
        writer.writerows(entries)

    return len(entries), len(subparts)


def resolve_default_content_repo() -> pathlib.Path:
    env_path = os.environ.get("DHAMMA_CONTENT_REPO", "").strip()
    if env_path:
        return pathlib.Path(env_path).expanduser().resolve()
    return (REPO_ROOT.parent / "dhamma_content").resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build CIT Voice Studio Pāli/Burmese CSV dictionary.")
    parser.add_argument(
        "--content-repo",
        default=str(resolve_default_content_repo()),
        help="Path to theartofnoting/dhamma_content checkout (or set DHAMMA_CONTENT_REPO)",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_CSV_OUT),
        help="Output CSV path (default: dictionaries/pali_viet_tts_dictionary.csv)",
    )
    args = parser.parse_args()

    total, subparts = build_dictionary(pathlib.Path(args.content_repo).resolve(), pathlib.Path(args.output).resolve())
    print(f"Wrote {total} entries to {args.output} (subparts={subparts})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
