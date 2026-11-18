"""Rule checks on a 最高法院 判決 that need no AI (from the judgment_lab experiment, 2026-11-18).

- outcome(): what the 主文 decided (發回 / 一部發回 / 駁回 …). 13/13 correct in the experiment.
- court_stance(): whether one 本院 sentence keeps (AGREE) or faults (DISAGREE) the lower court, from fixed
  evaluative phrases such as 「核無違誤」「尚嫌速斷」. Used to flag an AI issue row whose stance the court's own
  wording contradicts, and to list evaluations the AI table does not cover. Never overrides the AI; only warns.
"""
import re

# ------------------------------------------------------------------ outcome (主文)
OUTCOME_TEXT = {
    "REMAND": "原判決廢棄，發回更審",
    "REVERSE": "原判決廢棄，由本院自為判決",
    "PARTIAL_REMAND": "原判決一部廢棄、發回更審，其餘維持",
    "PARTIAL_REVERSE": "原判決一部廢棄、由本院自為判決，其餘維持",
    "DISMISS": "上訴駁回（維持原判決）",
    "RETRIAL_DISMISS": "再審之訴駁回",
}
OUTCOME_BASIS = "依主文的文字判斷（規則，不用 AI）"


def outcome(main: str) -> str | None:
    """REMAND | REVERSE | PARTIAL_REMAND | PARTIAL_REVERSE | DISMISS | RETRIAL_DISMISS, or None (no rule fits)."""
    m = re.sub(r"\s", "", main or "")
    if "廢棄" in m:
        before = m.split("廢棄")[0]
        partial = "原判決關於" in before or bool(re.search(r"除(?!假執行)", before))
        remand = "發回" in m
        return ("PARTIAL_" if partial else "") + ("REMAND" if remand else "REVERSE")
    if re.search(r"再審之訴(?:均)?駁回", m):
        return "RETRIAL_DISMISS"
    if "上訴駁回" in m or "上訴均駁回" in m:
        return "DISMISS"
    return None


# ------------------------------------------------------------------ the court's evaluative phrases
# AGREE first: 「核無違誤」 must not be read as the DISAGREE word 「違誤」.
_AGREE = re.compile(r"(?:核|洵|尚|自|並|均|亦|要|即)無(?:違誤|違背|不合|不當)|經核於法|於法(?:並|核|洵)?無違|無違背法令"
                    r"|仍應(?:予)?維持")
_DISAGREE = re.compile(r"可議|速斷|率斷|滋疑義|研求(?:之)?餘地|斟酌之餘地|不備理由|適用不當|違誤|於法有違|難謂合法"
                       r"|難謂無違|於法未合|尚有未合|殊有未洽|有欠允洽|未遑|尚非無疑|顯有未當")
_APPEAL_SUMMARY = re.compile(r"上訴(?:論旨|意旨)")


def court_stance(sentence: str) -> tuple[str, str] | None:
    """(AGREE | DISAGREE, the phrase found) for one 本院 sentence, or None.
    A 「上訴論旨…」 sentence is read from its ending (非無理由 / 為有理由 -> DISAGREE; 非有理由 / 為無理由 -> AGREE)."""
    s = re.sub(r"\s", "", sentence)
    if _APPEAL_SUMMARY.search(s):
        m = re.search(r"非無理由|為有理由|即有理由", s)
        if m:
            return "DISAGREE", m.group(0)
        m = re.search(r"非有理由|為無理由|難認有理由", s)
        return ("AGREE", m.group(0)) if m else None
    m = _AGREE.search(s)
    if m:
        return "AGREE", m.group(0)
    m = _DISAGREE.search(s)
    return ("DISAGREE", m.group(0)) if m else None


def is_closing(sentence: str) -> bool:
    """The court's closing lines (上訴論旨… / 據上論結…) evaluate the whole appeal, not one issue."""
    return bool(_APPEAL_SUMMARY.search(sentence)) or "據上論結" in sentence
