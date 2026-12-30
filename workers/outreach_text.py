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


def hook_of(specs: str, lang: str = "en") -> str:
    """规格串里的第一个事实（如 "1.1 m turning circle" / "1,1 m draaicirkel"）。"""
    return specs.split(" en " if lang == "nl" else " and ")[0].strip()


def render(q: dict, c: dict, variant: str = "A") -> tuple[str, str]:
    """variant A = 痛点/场景开头（现行）；B = 产品事实开头（规格 + 工厂价）。"""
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
        hook = hook_of(p["specs_en"], "en")
        if variant == "B":
            subject = f"{q['group_name']} — {hook}, factory price"
            opener = (f"One fact first: {p['specs_en']}. That is what our 4-wheel scooter does, "
                      f"built by our factory {f['name_en']} in China with {f['certs_en']} — so you "
                      f"would be dealing with the manufacturer, not a trader. I'm {s['name_en']}, "
                      f"{s['title_en']} at {s['company_en']}.")
            about = (f"It is a 4-wheel mobility scooter sized for the pavement and doorway widths "
                     f"your customers actually have here.")
        else:
            subject = f"{q['group_name']} — 4-wheel scooter for narrow UK pavements"
            opener = (f"I'm {s['name_en']}, {s['title_en']} at {s['company_en']}. Our factory "
                      f"{f['name_en']} builds 4-wheel mobility scooters and power wheelchairs in China, "
                      f"with {f['certs_en']} — so you would be dealing with the manufacturer, not a trader.")
            about = (f"I'm writing about one model: {model} with {p['specs_en']}, sized for the "
                     f"pavement and doorway widths your customers actually have here.")
        paras = [
            f"Hi {q['group_name']} team,",
            opener,
            about,
            f"I saw {where}. Would a one-page spec, an FOB price and a 20-second kerb-climb video "
            f"be useful? If it's not for you, just say so and I won't write again.",
            sig,
            f"You are receiving this because {q['group_name']} is listed as a mobility dealer in "
            f"the UK. Reply \"stop\" and we remove you from our list.",
        ]
    else:
        where = f"uw vestiging in {cities[0]}" if cities else "uw bedrijf"
        hook = hook_of(p["specs_nl"], "nl")
        if variant == "B":
            subject = f"{q['group_name']} — {hook}, direct van de fabriek"
            opener = (f"Eerst één feit: {p['specs_nl']}. Dat is wat onze {p['category_nl']} haalt, "
                      f"gebouwd door onze fabriek {f['name_en']} in China met {f['certs_nl']} — dus "
                      f"direct met de fabrikant, niet met een handelshuis. Ik ben {s['name_en']}, "
                      f"{s['title_en']} van {s['company_en']}.")
            about = f"Het is een {p['category_nl']} passend bij de stoepen en deuropeningen hier."
        else:
            subject = f"{q['group_name']} — {p['category_nl']} met 1,1 m draaicirkel, fabrieksprijs"
            opener = (f"Ik ben {s['name_en']}, {s['title_en']} van {s['company_en']}. Onze fabriek "
                      f"{f['name_en']} maakt {p['category_nl']}en en elektrische rolstoelen in China, "
                      f"met {f['certs_nl']} — dus direct met de fabrikant, niet met een handelshuis.")
            about = (f"Ik mail u over één model: onze {p['category_nl']} met {p['specs_nl']}, passend bij "
                     f"de stoepen en deuropeningen hier.")
        paras = [
            f"Hallo {q['group_name']},",
            opener,
            about,
            f"Ik zag {where}, waar u al {brands_hint(q['brands'], 'nl')} verkoopt. Zal ik de specsheet, "
            f"de FOB-prijs en een filmpje van 20 seconden sturen? Zo niet, dan hoor ik dat graag "
            f"en mail ik u niet opnieuw.",
            sig,
            f"Deze mail komt omdat {q['group_name']} als dealer staat vermeld. Antwoord \"stop\" "
            f"en wij verwijderen u van de lijst.",
        ]
    return subject, "\n\n".join(paras) + "\n"


def render_followup(q: dict, c: dict, variant: str = "A") -> tuple[str, str]:
    """第二封跟进（首封发出 ≥7 天后、未退信未回复的组）。同主题加 Re:，不换新主题。"""
    s, f, p = c["sender"], c["factory"], c["product"]
    sig = _signature(s, f)
    base_subject, _ = render(q, c, variant)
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


def render_followup2(q: dict, c: dict, variant: str = "A") -> tuple[str, str]:
    """第三封（followup 1 之后 ≥followup2_after_days 天）：同主题加 Re:，只给工厂视频/案例邀约，不附报价。"""
    s, f, p = c["sender"], c["factory"], c["product"]
    sig = _signature(s, f)
    base_subject, _ = render(q, c, variant)
    subject = "Re: " + base_subject

    if q["country"] == "GB":
        paras = [
            f"Hi {q['group_name']} team,",
            f"Last note from me — if the timing is wrong, leave it and I won't write again.",
            f"Instead of another spec sheet, an easier option: a 15-minute video call from our "
            f"factory floor ({f['name_en']}, {f['certs_en']}), where we walk the scooter over a "
            f"kerb and through a narrow doorway while you ask questions. Or, if a reference helps "
            f"more, I can put you in touch with a dealer already stocking this model.",
            f"Reply \"call\" or \"reference\" and I'll set it up. If it's a no, reply \"no\".",
            sig,
            f"You are receiving this because {q['group_name']} is listed as a mobility dealer in "
            f"the UK. Reply \"stop\" and we remove you from our list.",
        ]
    else:
        paras = [
            f"Hallo {q['group_name']},",
            f"Mijn laatste bericht — komt het nu niet uit, laat het dan en ik mail u niet meer.",
            f"In plaats van weer een specsheet, iets makkelijkers: een videogesprek van 15 minuten "
            f"vanaf onze fabrieksvloer ({f['name_en']}, {f['certs_nl']}), waarin wij de "
            f"{p['category_nl']} over een stoeprand en door een smalle deuropening laten gaan "
            f"terwijl u vragen stelt. Of, als een referentie meer helpt: ik breng u in contact "
            f"met een dealer die dit model al verkoopt.",
            f"Antwoord \"bellen\" of \"referentie\" en ik regel het. Geen interesse? Antwoord \"nee\".",
            sig,
            f"Deze mail komt omdat {q['group_name']} als dealer staat vermeld. Antwoord \"stop\" "
            f"en wij verwijderen u van de lijst.",
        ]
    return subject, "\n\n".join(paras) + "\n"
