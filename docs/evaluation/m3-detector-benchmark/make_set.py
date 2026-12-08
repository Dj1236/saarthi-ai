"""SYNTHETIC language-ID candidate-selection set. Written by the AI assistant; NOT independently
verified by a native speaker. Labels: expected language, or a category expectation."""
import json
L = {
 "en": ["The invoice must be paid within thirty days of the delivery date.",
        "Please submit the signed application form at the district office.",
        "Our quarterly report shows steady growth in rural healthcare services.",
        "The committee will review all pending complaints before the next meeting.",
        "Customers can download their account statement from the official portal.",
        "This agreement remains valid until either party gives written notice.",
        "Students should bring their identity card to the examination hall.",
        "The water supply will be interrupted on Sunday for routine maintenance."],
 "hi": ["कृपया आवेदन पत्र के साथ अपना पहचान पत्र जमा करें।",
        "इस महीने की बिजली का बिल अगले सप्ताह तक भरना होगा।",
        "हमारी कंपनी ग्रामीण क्षेत्रों में स्वास्थ्य सेवाएं प्रदान करती है।",
        "बैठक में सभी लंबित शिकायतों पर विचार किया जाएगा।",
        "मैं कल सुबह दस बजे दफ्तर पहुंच जाऊंगा।",
        "बच्चों को परीक्षा भवन में मोबाइल फोन ले जाने की अनुमति नहीं है।",
        "रविवार को रखरखाव के कारण पानी की आपूर्ति बंद रहेगी।",
        "यह अनुबंध तब तक मान्य रहेगा जब तक कोई पक्ष लिखित सूचना नहीं देता।"],
 "mr": ["कृपया अर्जासोबत आपले ओळखपत्र जमा करावे.",
        "या महिन्याचे वीज बिल पुढच्या आठवड्यापर्यंत भरावे लागेल.",
        "आमची कंपनी ग्रामीण भागात आरोग्य सेवा पुरवते.",
        "बैठकीत सर्व प्रलंबित तक्रारींवर विचार केला जाईल.",
        "मी उद्या सकाळी दहा वाजता कार्यालयात पोहोचेन.",
        "विद्यार्थ्यांना परीक्षा केंद्रात मोबाईल फोन नेण्याची परवानगी नाही.",
        "रविवारी देखभालीमुळे पाणीपुरवठा बंद राहील.",
        "हा करार कोणत्याही पक्षाने लेखी सूचना देईपर्यंत वैध राहील."],
 "ne": ["कृपया निवेदनसँग आफ्नो परिचयपत्र पेश गर्नुहोस्।",
        "यो महिनाको बिजुलीको बिल अर्को हप्तासम्म तिर्नुपर्नेछ।",
        "हाम्रो कम्पनीले ग्रामीण क्षेत्रमा स्वास्थ्य सेवा प्रदान गर्छ।",
        "बैठकमा सबै बाँकी उजुरीहरूमाथि छलफल गरिनेछ।",
        "म भोलि बिहान दस बजे कार्यालय पुग्नेछु।",
        "विद्यार्थीहरूलाई परीक्षा भवनमा मोबाइल फोन लैजान अनुमति छैन।",
        "आइतबार मर्मतसम्भारका कारण खानेपानी आपूर्ति बन्द हुनेछ।",
        "यो सम्झौता कुनै पक्षले लिखित सूचना नदिएसम्म मान्य रहनेछ।"],
 "gu": ["કૃપા કરીને અરજી સાથે તમારું ઓળખપત્ર જમા કરો.",
        "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે.",
        "અમારી કંપની ગ્રામીણ વિસ્તારોમાં આરોગ્ય સેવાઓ પૂરી પાડે છે.",
        "બેઠકમાં તમામ બાકી ફરિયાદો પર વિચાર કરવામાં આવશે.",
        "હું કાલે સવારે દસ વાગ્યે ઓફિસ પહોંચી જઈશ.",
        "વિદ્યાર્થીઓને પરીક્ષા ખંડમાં મોબાઇલ ફોન લઈ જવાની પરવાનગી નથી.",
        "રવિવારે જાળવણીને કારણે પાણી પુરવઠો બંધ રહેશે.",
        "આ કરાર કોઈ પક્ષ લેખિત સૂચના ન આપે ત્યાં સુધી માન્ય રહેશે."],
}
SHORT = {"en": ["Total amount", "Paid", "Thank you", "Invoice No."],
         "hi": ["कुल राशि", "मेरा नाम", "यह है", "नहीं है"],
         "mr": ["एकूण रक्कम", "माझे नाव", "आहे का", "नाही आहे"],
         "ne": ["जम्मा रकम", "मेरो नाम", "छ कि छैन", "छैन"],
         "gu": ["કુલ રકમ", "આભાર", "મારું નામ", "નથી"]}
AMBIG = ["भारत सरकार", "नमस्कार", "राष्ट्रीय विद्यालय", "प्रमाणपत्र", "दिनांक", "विषय"]
MIXED = [("Please send the invoice कल तक ज़रूर भेज दीजिए।", ["en", "hi"]),
         ("मीटिंग का agenda attach कर दिया है, please review.", ["hi", "en"]),
         ("Total amount payable કુલ ચૂકવવાપાત્ર રકમ છે.", ["en", "gu"]),
         ("કૃપા કરીને invoice ની copy મોકલો.", ["gu", "en"]),
         ("Please submit the form आज संध्याकाळपर्यंत अर्ज जमा करा.", ["en", "mr"]),
         ("Please submit the form आज बेलुकासम्म निवेदन पेश गर्नुहोस्।", ["en", "ne"]),
         ("कृपया बिल भेजें और કૃપા કરીને બિલ મોકલો.", ["hi", "gu"]),
         ("The meeting is scheduled for Monday. बैठक सोमवार को सुबह दस बजे होगी।", ["en", "hi"])]
DIGITS = ["12345", "०१२३४५", "૧૨૩૪૫", "15/08/2024", "₹ 1,25,000.00"]
OOS = {"bn": ["অনুগ্রহ করে আবেদনপত্রের সাথে পরিচয়পত্র জমা দিন।",
              "এই মাসের বিদ্যুৎ বিল আগামী সপ্তাহের মধ্যে পরিশোধ করতে হবে।",
              "আমাদের কোম্পানি গ্রামীণ এলাকায় স্বাস্থ্যসেবা প্রদান করে।",
              "সভায় সমস্ত অমীমাংসিত অভিযোগ বিবেচনা করা হবে।"],
       "ta": ["தயவுசெய்து விண்ணப்பத்துடன் உங்கள் அடையாள அட்டையை சமர்ப்பிக்கவும்.",
              "இந்த மாத மின்சார கட்டணத்தை அடுத்த வாரத்திற்குள் செலுத்த வேண்டும்.",
              "எங்கள் நிறுவனம் கிராமப்புறங்களில் சுகாதார சேவைகளை வழங்குகிறது.",
              "கூட்டத்தில் நிலுவையில் உள்ள அனைத்து புகார்களும் பரிசீலிக்கப்படும்."]}
def nul_every(s, n): return "".join("\x00" if i % n == n - 1 else c for i, c in enumerate(s))
CORRUPT = [nul_every(L["hi"][1], 3), nul_every(L["gu"][1], 3),
           L["hi"][0].encode().decode("latin-1"), "\x00" * 12, "@@##$$%%^^&&**"]
rows = []
for lang, xs in L.items():
    rows += [{"cat": "long", "text": x, "expect": lang} for x in xs]
for lang, xs in SHORT.items():
    rows += [{"cat": "short", "text": x, "expect": lang} for x in xs]
rows += [{"cat": "ambiguous", "text": x, "expect": "hi|mr|ne"} for x in AMBIG]
rows += [{"cat": "mixed", "text": x, "expect": "+".join(ls)} for x, ls in MIXED]
rows += [{"cat": "digits", "text": x, "expect": "und"} for x in DIGITS]
for lang, xs in OOS.items():
    rows += [{"cat": "out_of_set", "text": x, "expect": "und", "true_lang": lang} for x in xs]
rows += [{"cat": "corrupted", "text": x, "expect": "und"} for x in CORRUPT]
for i, r in enumerate(rows): r["id"] = i
json.dump({"synthetic": True, "note": __doc__, "rows": rows}, open("benchset.json", "w"), ensure_ascii=False, indent=1)
from collections import Counter
print(len(rows), Counter(r["cat"] for r in rows), Counter(r["expect"] for r in rows if r["cat"] in ("long", "short")))
