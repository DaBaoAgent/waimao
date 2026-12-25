"""邮件正文渲染（GB / NL），render_outbox 与 send_mail 共用。"""

BRAND_NAMES = {
    "invacare": "Invacare", "van os": "Van Os", "dhg": "DHG", "alber": "Alber",
    "küsch": "Küschall", "kusch": "Küschall", "pride": "Pride", "linido": "Linido",
    "sunrise": "Sunrise", "ottobock": "Ottobock", "permobil": "Permobil", "meyra": "Meyra",
    "quingo": "Quingo", "tga": "TGA", "drive devilbiss": "Drive DeVilbiss",
}


def brands_hint(raw: str, lang: str = "en") -> str:
    names = [BRAND_NAMES.get(b.strip().lower(), b.strip().title())
             for b in (raw or "").split(";") if b.strip()]
    names = list(dict.fromkeys(names))[:3]
    if len(names) <= 1:
        return names[0] if names else "mobility equipment"
    joiner = " en " if lang == "nl" else " and "
    return ", ".join(names[:-1]) + joiner + names[-1]


def _signature(s: dict, f: dict) -> str:
    lines = [s["name_en"], f"{s['title_en']}, {s['company_en']}", f"Factory: {f['name_en']}"]
    contact = " | ".join(x for x in (s.get("phone", ""), s.get("website", "")) if x)
    if contact:
        lines.append(contact)
    return "\n".join(lines)


def render(q: dict, c: dict) -> tuple[str, str]:
    s, f, p = c["sender"], c["factory"], c["product"]
    cities = [x for x in (q["cities"] or "").split(";") if x]
    sig = _signature(s, f)

    if q["country"] == "GB":
        model = f"our {p['category_en']}" + (f" {p['model']}" if p["model"] else "")
        if int(q["branches"]) > 1 and cities:
            where = "your stores in " + " and ".join(cities[:2])
        elif cities:
            where = f"your shop in {cities[0]}"
        else:
            where = "your company online"
        subject = f"{q['group_name']} — 4-wheel scooter for narrow UK pavements"
        paras = [
            f"Hi {q['group_name']} team,",
            f"I'm {s['name_en']}, {s['title_en']} at {s['company_en']}. Our factory "
            f"{f['name_en']} builds 4-wheel mobility scooters and power wheelchairs in China, "
            f"with {f['certs_en']} — so you would be dealing with the manufacturer, not a trader.",
            f"I'm writing about one model: {model} with {p['specs_en']}, sized for the pavement "
            f"and doorway widths your customers actually have here.",
            f"I saw {where}. Would a one-page spec, an FOB price and a 20-second kerb-climb video "
            f"be useful? If it's not for you, just say so and I won't write again.",
            sig,
            f"You are receiving this because {q['group_name']} is listed as a mobility dealer in "
            f"the UK. Reply \"stop\" and we remove you from our list.",
        ]
    else:
        subject = f"{q['group_name']} — {p['category_nl']} met 1,1 m draaicirkel, fabrieksprijs"
        where = f"uw vestiging in {cities[0]}" if cities else "uw bedrijf"
        paras = [
            f"Hallo {q['group_name']},",
            f"Ik ben {s['name_en']}, {s['title_en']} van {s['company_en']}. Onze fabriek "
            f"{f['name_en']} maakt {p['category_nl']}en en elektrische rolstoelen in China, "
            f"met {f['certs_nl']} — dus direct met de fabrikant, niet met een handelshuis.",
            f"Ik mail u over één model: onze {p['category_nl']} met {p['specs_nl']}, passend bij "
            f"de stoepen en deuropeningen hier.",
            f"Ik zag {where}, waar u al {brands_hint(q['brands'], 'nl')} verkoopt. Zal ik de specsheet, "
            f"de FOB-prijs en een filmpje van 20 seconden sturen? Zo niet, dan hoor ik dat graag "
            f"en mail ik u niet opnieuw.",
            sig,
            f"Deze mail komt omdat {q['group_name']} als dealer staat vermeld. Antwoord \"stop\" "
            f"en wij verwijderen u van de lijst.",
        ]
    return subject, "\n\n".join(paras) + "\n"


def render_followup(q: dict, c: dict) -> tuple[str, str]:
    """第二封跟进（首封发出 ≥7 天后、未退信未回复的组）。同主题加 Re:，不换新主题。"""
    s, f, p = c["sender"], c["factory"], c["product"]
    sig = _signature(s, f)
    base_subject, _ = render(q, c)
    subject = "Re: " + base_subject

    if q["country"] == "GB":
        paras = [
            f"Hi {q['group_name']} team,",
            f"A short follow-up on my note a couple of weeks ago — I know how busy a dealership "
            f"inbox gets, so this is my last one.",
            f"Short version: our factory {f['name_en']} ({f['certs_en']}) builds a 4-wheel "
            f"mobility scooter with {p['specs_en']}, sized for the pavement and doorway widths "
            f"your customers actually have here — and we supply dealers direct from the factory.",
            f"If a one-page spec, an FOB price and the 20-second kerb-climb video would be useful, "
            f"just reply \"send it\". If it's not a fit, reply \"no\" and I won't write again.",
            sig,
            f"You are receiving this because {q['group_name']} is listed as a mobility dealer in "
            f"the UK. Reply \"stop\" and we remove you from our list.",
        ]
    else:
        paras = [
            f"Hallo {q['group_name']},",
            f"Een korte opvolging op mijn mail van een paar weken geleden — ik weet dat een "
            f"dealer-inbox snel volloopt, dus dit is mijn laatste bericht.",
            f"Kort samengevat: onze fabriek {f['name_en']} ({f['certs_nl']}) maakt een "
            f"{p['category_nl']} met {p['specs_nl']}, passend bij de stoepen en deuropeningen hier "
            f"— en wij leveren rechtstreeks aan dealers, tegen fabrieksprijs.",
            f"Zal ik de specsheet, de FOB-prijs en het filmpje van 20 seconden sturen? Antwoord "
            f"\"ja\" en ik stuur het meteen; geen interesse? Antwoord \"nee\", dan laten wij u "
            f"verder met rust.",
            sig,
            f"Deze mail komt omdat {q['group_name']} als dealer staat vermeld. Antwoord \"stop\" "
            f"en wij verwijderen u van de lijst.",
        ]
    return subject, "\n\n".join(paras) + "\n"
