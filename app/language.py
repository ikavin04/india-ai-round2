import re

STATUS = {
    "PLACED": ("Order placed.", "ஆர்டர் பதிவாகியுள்ளது.", "Order place aayiduchu."),
    "ACCEPTED": ("The restaurant accepted your order.", "உணவகம் உங்கள் ஆர்டரை ஏற்றுள்ளது.", "Restaurant unga order-a accept pannitaanga."),
    "READY": ("Your food is ready.", "உங்கள் உணவு தயார்.", "Unga saapadu ready."),
    "PICKED_UP": ("The rider picked up your food.", "டெலிவரி பணியாளர் உணவை எடுத்துச் சென்றுள்ளார்.", "Rider unga food-a pickup pannitaanga."),
    "DELIVERED": ("Delivered.", "டெலிவரி முடிந்தது.", "Delivery mudinjiduchu."),
    "CANCELLED": ("Order cancelled.", "ஆர்டர் ரத்து செய்யப்பட்டது.", "Order cancel aayiduchu.")
}
REASONS = {
    "NONE": ("", "", ""),
    "PAYMENT_PENDING": ("Payment is unconfirmed.", "பணம் செலுத்தியது உறுதியாகவில்லை.", "Payment innum confirm aagala."),
    "RESTAURANT_REVIEW": ("Paid over 10 minutes ago. Restaurant acceptance is pending.", "பணம் உறுதியாகி 10 நிமிடங்களுக்கு மேல் ஆகிறது. உணவகம் இன்னும் ஏற்கவில்லை.", "Payment confirm aagi 10 nimisham mela aachu. Restaurant innum accept pannala."),
    "RESTAURANT_PREPARATION": ("Over 10 minutes since acceptance. Food readiness is unconfirmed.", "ஏற்று 10 நிமிடங்களுக்கு மேல் ஆகிறது. உணவு தயாரானதாகத் தகவல் இல்லை.", "Accept panni 10 nimisham mela aachu. Food ready-nu update varala."),
    "AWAITING_RIDER": ("Food has been ready for over 30 seconds. No rider assigned yet.", "உணவு தயாராகி 30 வினாடிகளுக்கு மேல் ஆகிறது. இன்னும் பணியாளர் நியமிக்கப்படவில்லை.", "Food ready aagi 30 seconds mela aachu. Rider innum assign aagala."),
    "DISPATCH_IN_PROGRESS": ("Looking for a rider.", "டெலிவரி பணியாளரைத் தேடுகிறோம்.", "Rider theditu irukkom."),
    "RIDER_LOCATION_STALE": ("No fresh rider location in 60 seconds. The cause is unknown.", "60 வினாடிகளாகப் புதிய இடத் தகவல் இல்லை. காரணம் தெரியவில்லை.", "60 seconds-a rider location update illa. Kaaranam theriyala."),
    "NO_CONFIRMED_DELAY": ("No delay is confirmed.", "தாமதம் உறுதியாகவில்லை.", "Delay confirm aagala.")
}

def preferences(question, language, past):
    q=question.casefold()
    if language=="auto":
        if "tanglish" in q or re.search(r"\b(enga|enge|enna|enoda|ennoda|eppo|yen|aachu|irukku|varum|aagum|evlo|sollu|ippo|innum|enakku)\b",q):
            language="tanglish"
        elif "tamil" in q or re.search(r"[\u0b80-\u0bff]",q):
            language="ta"
        elif "english" in q or not past:
            language="en"
        else:
            language=past["language"]
    if re.search("why|late|delay|yen|kaaranam|ஏன்|தாமத|காரண",q):
        intent="delay"
    elif re.search("eta|when|how long|eppo|evlo|எப்போது|எப்போ|எவ்வளவு",q):
        intent="eta"
    elif re.search("where|status|enga|enge|எங்கே|எங்க",q):
        intent="status"
    else:
        intent=past["intent"] if past else "status"
    return language,intent

def render(s,reason,language,intent):
    i=("en","ta","tanglish").index(language)
    status=STATUS[s["status"]][i]
    if s["status"]=="READY" and s["rider_id"]:
        status+=" "+("Rider assigned.","பணியாளர் நியமிக்கப்பட்டுள்ளார்.","Rider assign aayitaanga.")[i]
    if reason=="NONE":
        return status
    seconds=s["eta_seconds"]
    if seconds is None:
        eta=("Arrival time is unavailable.","வரும் நேரம் தெரியவில்லை.","Delivery time innum theriyala.")[i]
    else:
        n=(seconds+59)//60
        eta=(f"About {n} minutes remaining.",f"இன்னும் சுமார் {n} நிமிடங்கள்.",f"Innum approx {n} nimisham.")[i]
    why=REASONS[reason][i]
    if intent=="eta": return f"{eta} {status} {why}".strip()
    if intent=="delay": return f"{why} {status} {eta}".strip()
    return f"{status} {why} {eta}".strip()
