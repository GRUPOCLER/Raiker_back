"""Genera data/catalogo.json desde main-products.js (traduccion provisional a espanol)."""
import json, re, sys
GRUPOS = {"Agriculture":"Agricultura","Construction":"Construccion","Forestry and garden":"Forestal y jardin",
 "Generators":"Generadores","Industry and workshop":"Industria y taller","Pumping":"Bombeo"}
FAM = {"Agricultural cutters":"Cortadoras agricolas","Agricultural mowers":"Segadoras agricolas","Agricultural tractors":"Tractores agricolas",
"Bagging machines":"Embolsadoras","Choppers":"Picadoras","Coffee mills":"Molinos de cafe","Coffee pulpers":"Despulpadoras de cafe",
"Corn grinders":"Molinos de maiz","Earth augers":"Barrenos de tierra","Foggers":"Nebulizadoras","Junior mills":"Molinos junior",
"Milking machines":"Ordenadoras","Mills":"Molinos","Mist blowers":"Aspersoras de motor","Pellet mills":"Peletizadoras","Power tillers":"Motocultores",
"Rotary cultivators":"Cultivadoras rotativas","Seeders":"Sembradoras","Shellers":"Desgranadoras","Shellers and huskers":"Desgranadoras y despajadoras",
"Skid-mounted sprayers":"Aspersoras de patin","Sprayers":"Aspersoras","Trenchers":"Zanjadoras","Wood chippers":"Trituradoras de ramas",
"Concrete cutters":"Cortadoras de concreto","Concrete mixers":"Revolvedoras de concreto","Excavators":"Excavadoras","Hammers":"Martillos",
"Hydraulic pallet jacks":"Patines hidraulicos","Light towers":"Torres de luz","Line stripers":"Trazadoras de lineas","Plate compactors":"Placas compactadoras",
"Power trowels":"Allanadoras","Rebar cutters":"Cortadoras de varilla","Tamping rammer engines":"Motores para bailarinas","Tamping rammers":"Bailarinas",
"Vibrators":"Vibradores","Vibratory rollers":"Rodillos vibratorios","Vibratory screeds":"Reglas vibratorias","Blowers":"Sopladoras",
"Brush cutters":"Desbrozadoras","Chainsaws":"Motosierras","Edgers":"Bordeadoras","Grass mowers":"Cortadoras de pasto","Hedge trimmers":"Podadoras de setos",
"Lawn mower engines":"Motores para podadora","Lawn mowers":"Podadoras de pasto","Mini chainsaws":"Minisierras","Riding mowers":"Podadoras de montar",
"Sweepers":"Barredoras","Portable generators":"Generadores portatiles","Stationary generators":"Generadores estacionarios","Compressors":"Compresores",
"Engines and motors":"Motores","Face shields":"Caretas","Hand tools":"Herramientas manuales","Hydraulic jacks":"Gatos hidraulicos","Jointers":"Cepillos",
"Jumper cables":"Cables pasacorriente","Paint sprayers":"Pistolas de pintura","Power tools":"Herramientas electricas","Pressure washers":"Hidrolavadoras",
"Vacuums":"Aspiradoras","WEG motors":"Motores WEG","Welders":"Soldadoras","Welding guns":"Pistolas de soldar","Agricultural equipment":"Equipo agricola",
"Presses":"Prensas","Scales":"Basculas","Booster pumps":"Presurizadoras","Engine-driven pumps":"Motobombas","Irrigation sprinklers":"Aspersores de riego",
"Solar-powered pumps":"Bombas solares","Submersible drainage and cistern pumps":"Bombas sumergibles de drenaje y cisterna","Submersible well pumps":"Bombas sumergibles de pozo"}
NA = {"Agricultural equipment":"Agricultura","Presses":"Industria y taller","Scales":"Industria y taller","Vibrators":"Construccion"}
TERMS = [("Concrete mixer","Revolvedora de concreto"),("Brush cutter","Desbrozadora"),("Tamping rammer","Bailarina"),("Pressure washer","Hidrolavadora"),("Lawn mower","Podadora de pasto"),("Plate compactor","Placa compactadora"),("Forage chopper","Picadora de forraje"),("Chainsaw manual of use agricultural","Motosierra manual de uso agricola"),("Equipment of irrigation use agricultural","Equipo de riego de uso agricola"),("use agricultural","de uso agricola"),
("agricultural","agricola"),("Agricultural","Agricola"),("irrigation","riego"),("Equipment","Equipo"),("electric","electrico"),("Engine-driven","Motobomba"),
("engine","motor"),("Engine","Motor"),("Cutter","Cortadora"),("cutter","cortadora"),("manual","manual"),("Sprayer","Aspersora"),("sprayer","aspersora"),
("Generator","Generador"),("generator","generador"),("battery","bateria"),("batteries","baterias"),("bag","bolsa"),("Brush","Desbrozadora"),("gasoline","gasolina"),
("Chainsaw","Motosierra"),("Concrete","Concreto"),("concrete","concreto"),("mixer","revolvedora"),("corn","maiz"),("chopper","picadora"),("forage-chopper","picadora de forraje"),
("forage","forraje"),("bar","barra"),("Pressure","Presion"),("pressure","presion"),("washer","lavadora"),("Welder","Soldadora"),("welder","soldadora"),("discharge","descarga"),
("single-phase","monofasico"),("three-phase","trifasico"),("Compressor","Compresor"),("compressor","compresor"),("Grinder","Esmeriladora"),("Barrel","Barril"),("Set","Juego"),
("mower","podadora"),("Lawn","Pasto"),("lawn","pasto"),("portable","portatil"),("impact","impacto"),("double","doble"),("Hammer","Martillo"),("hammer","martillo"),
("Saw","Sierra"),("stainless steel","acero inoxidable"),("steel","acero"),("drill","taladro"),("Drill","Taladro"),("pcs","pzas"),("pieces","piezas"),("Vibrator","Vibrador"),
("air","aire"),("Sheller","Desgranadora"),("sheller","desgranadora"),("cutting","corte"),("Pliers","Pinzas"),("Wrench","Llave"),("rammer","bailarina"),("Tamping","Bailarina"),
("head","cabezal"),("pump","bomba"),("accessories","accesorios"),("Plate","Placa"),("compactor","compactadora"),("starter","marcha"),("Blower","Sopladora"),("neck","cuello"),
("angle","angular"),("electronic","electronico"),("Face","Careta"),("shield","proteccion"),("professional","profesional"),("spray","aspersion"),("lance","lanza"),
("diameter","diametro"),("charger","cargador"),("bench","banco"),("blade","cuchilla"),("base","base"),("quiet","silenciosa"),("high","alta"),("Power","Potencia"),("type","tipo"),
("Mill","Molino"),("cordless","inalambrico"),("Sprinkler","Aspersor"),("quick","rapido"),("iron","hierro"),("demolition","demolicion"),("preheater","precalentador"),("blue","azul"),
("straight","recto"),("screwdriver","desarmador"),("Screwdriver","Desarmador"),("disc","disco"),("Vacuum","Aspiradora"),("wood","madera"),("tool","herramienta"),("Gun","Pistola"),
("gun","pistola"),("Screw","Tornillo"),("liquids","liquidos"),("Tractor","Tractor"),("vibratory","vibratorio"),("black","negro"),("Stationary","Estacionario"),("tip","punta"),
("cable","cable"),("pistons","pistones"),("trowel","allanadora"),("handle","mango"),("tank","tanque"),("case","estuche"),("without","sin"),("valve","valvula"),("Shears","Tijeras"),
("Rotary","Rotativo"),("cultivator","cultivadora"),("repair","reparacion"),("centrifugal","centrifuga"),("rod","varilla"),("Roller","Rodillo"),("tracking","rastreo"),
("satellite","satelital"),("telescopic","telescopico"),("spraying","aspersion"),("tiller","motocultor"),("housing","carcasa"),("Diesel","Diesel"),("diesel","diesel"),
("Jointer","Cepillo"),("includes","incluye"),("grain","grano"),("Scale","Bascula"),("plastic","plastico"),("Level","Nivel"),("service","servicio"),("long","largo"),("Light","Luz"),
("tower","torre"),("lamp","lampara")]
TERMS.sort(key=lambda t:-len(t[0]))
SIMPLE = [(" of "," de "),(" with "," con "),(" for "," para "),(" and "," y "),(" in "," en "),(" use "," uso "),(" without "," sin ")]
def traducir(t):
    t=" "+re.sub(r"\s+"," ",t).strip()+" "
    for a,b in SIMPLE: t=t.replace(a,b)
    for a,b in TERMS: t=re.sub(r"(?<![A-Za-z])"+re.escape(a)+r"(?![A-Za-z])",b,t)
    for a,b in SIMPLE: t=t.replace(a,b)
    t=re.sub(r"\b(\w+) \1\b",r"\1",t,flags=re.I)
    return t.strip()
INGLES=re.compile(r"\b(with|of|the|engine|use|for|and|cutter|bag|set|head)\b",re.I)
s=open(sys.argv[1],encoding="utf-8").read()
d=json.loads(s[s.index("[["):s.rindex("]]")+2])
out=[];vistos={};rep=set()
for sku,desc,g,f in d:
    sku=sku.strip();desc0=re.sub(r"\s+"," ",desc).strip()
    na=g=="Not applicable"
    grupo=NA[f] if na else GRUPOS[g]
    td=traducir(desc0)
    vistos.setdefault(desc0.lower(),[]).append(sku)
    out.append({"sku":sku,"descripcion":td,"original":desc0,"grupo":grupo,"familia":FAM[f],
      "revisar":bool(na or INGLES.search(td))})
for k,v in vistos.items():
    if len(v)>1: rep.update(v)
for o in out:
    if o["sku"] in rep: o["revisar"]=True
json.dump(out,open("data/catalogo.json","w",encoding="utf-8"),ensure_ascii=False,indent=0)
print(len(out),"skus; por revisar:",sum(o["revisar"] for o in out),"; sku duplicados:",len(out)-len({o['sku'] for o in out}))
for o in out[:6]: print(o["descripcion"])
