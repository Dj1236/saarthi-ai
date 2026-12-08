"""SYNTHETIC supplementary set (v1-supplement): unsupported, empty and corrupted cases that the
92-item candidate-selection set did not cover. Written by the AI assistant; NOT independently
verified by a native speaker. 'expect' is the result the proposed M3 rule should give:
a language code, 'und', or 'en+unassigned' (English plus letters of an unsupported script)."""
import hashlib
import json

HI = "इस महीने की बिजली का बिल अगले सप्ताह तक भरना होगा।"
GU = "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે."
EN = "Please submit the signed application form at the district office."

rows = []
def add(cat, text, expect, note=""):
    rows.append({"cat": cat, "text": text, "expect": expect, "note": note})

for t in ["", " ", "\n\t\n", " ​"]:
    add("empty", t, "und")
for t in ["₹ ५००/-", "૧૫-૦૮-૨૦૨૪", "+91 98765 43210", "---- **** ----"]:
    add("digits_symbols", t, "und")
for lang, t in [("pa", "ਕਿਰਪਾ ਕਰਕੇ ਅਰਜ਼ੀ ਦੇ ਨਾਲ ਆਪਣਾ ਪਛਾਣ ਪੱਤਰ ਜਮ੍ਹਾਂ ਕਰੋ।"),
                ("ur", "براہ کرم درخواست کے ساتھ اپنا شناختی کارڈ جمع کرائیں۔"),
                ("te", "దయచేసి దరఖాస్తుతో పాటు మీ గుర్తింపు కార్డును సమర్పించండి."),
                ("ru", "Пожалуйста, приложите к заявлению удостоверение личности."),
                ("zh", "请在申请表中附上您的身份证件，并在截止日期前提交。")]:
    add("unsupported_script", t, "und", lang)
for lang, t in [("fr", "Veuillez joindre votre pièce d'identité à la demande avant vendredi."),
                ("es", "Por favor adjunte su documento de identidad a la solicitud antes del viernes."),
                ("de", "Bitte fügen Sie dem Antrag bis Freitag Ihren Personalausweis bei.")]:
    add("unsupported_latin", t, "und", lang)
for lang, t in [("sa", "सर्वे भवन्तु सुखिनः सर्वे सन्तु निरामयाः सर्वे भद्राणि पश्यन्तु।"),
                ("gom", "हांव गोंयांत रावता आनी म्हाका कोंकणी भास उलोवंक आवडटा."),
                ("bho", "हम काल्ह बजार जाइब आ उहाँ से तरकारी कीन के ले आइब।")]:
    add("unsupported_devanagari", t, "und", lang)
add("mixed_unsupported", EN + " অনুগ্রহ করে জমা দিন।", "en+unassigned", "en+bn, English majority")
add("mixed_unsupported", "Total amount payable is due. கட்டணத்தை அடுத்த வாரத்திற்குள் செலுத்த வேண்டும்.", "und", "en+ta, Tamil majority")
add("mojibake", HI.encode().decode("cp1252", errors="replace"), "und", "hi UTF-8 read as cp1252")
add("mojibake", GU.encode().decode("cp1252", errors="replace"), "und", "gu UTF-8 read as cp1252")
add("mojibake", EN.encode("utf-16-le").decode("latin-1"), "und", "en UTF-16 read as latin-1 (NULs)")
add("control", HI[:20] + "\u0085" + HI[20:], "und", "C1 NEL inside hi")
add("control", GU[:20] + "\x7f" + GU[20:], "und", "DEL inside gu")
add("control", EN + "\x0c", "und", "form feed after en")
add("replacement_char", HI.replace("ि", "\ufffd"), "hi", "U+FFFD for one vowel sign; still >= 20 letters")
for i, r in enumerate(rows):
    r["id"] = f"s{i}"
body = json.dumps({"synthetic": True, "note": __doc__, "rows": rows}, ensure_ascii=False, indent=1)
open("supplement.json", "w").write(body + "\n")
print(len(rows), "rows; sha256", hashlib.sha256((body + "\n").encode()).hexdigest())
