from flask import Flask, request, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
import requests
import sqlite3
import json
from datetime import datetime
from spatial import buscar_manzana

app = Flask(__name__)
app.secret_key = "92774"
DB_PATH = "/home/valeleiva/geocoder_app/searches.db"


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

@app.post("/api/register/")
def register():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"error": "email y password requeridos"}), 400

    pw_hash = generate_password_hash(password)
    created_at = datetime.now().isoformat(timespec="seconds")

    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO users(email, password_hash, created_at) VALUES (?,?,?)",
                (email, pw_hash, created_at)
            )
            conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Ese email ya existe"}), 409

    return jsonify({"ok": True})

@app.post("/api/login/")
def login():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    with db() as conn:
        u = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()

    if not u or not check_password_hash(u["password_hash"], password):
        return jsonify({"error": "Credenciales incorrectas"}), 401

    session["user_id"] = u["id"]
    return jsonify({"ok": True})

@app.post("/api/logout/")
def logout():
    session.pop("user_id", None)
    return jsonify({"ok": True})

@app.get("/api/me/")
def me():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"error": "No logueado"}), 401

    with db() as conn:
        u = conn.execute("SELECT id,email,created_at FROM users WHERE id=?", (uid,)).fetchone()
        p = conn.execute("SELECT * FROM user_profile WHERE user_id=?", (uid,)).fetchone()

    user = dict(u)
    profile = dict(p) if p else None
    if profile and profile.get("censo_json"):
        try:
            profile["censo_json"] = json.loads(profile["censo_json"])
        except:
            pass

    return jsonify({"user": user, "profile": profile})

def _norm_manzent(mz):
    if mz is None:
        return None
    # quita .0 típico de excel
    s = str(mz).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def log_search(address, formatted, lat, lng, manzana_data):
    """
    Guarda 1 fila por búsqueda + polígono GeoJSON si existe.
    Evita duplicado inmediato (misma address + manzent consecutivo).
    """
    created_at = datetime.now().isoformat(timespec="seconds")

    manzent = None
    comuna = None
    distrito = None
    polygon_geojson = None
    polygon_bbox = None
    props_json = None

    if manzana_data:
        props = manzana_data.get("props") or {}
        feature = manzana_data.get("feature")
        bbox = manzana_data.get("bbox")

        manzent = _norm_manzent(props.get("MANZENT"))
        comuna = props.get("COMUNA")
        distrito = props.get("DISTRITO")

        if feature:
            polygon_geojson = json.dumps(feature, ensure_ascii=False)
        if bbox:
            polygon_bbox = ",".join(map(str, bbox))

        props_json = json.dumps(props, ensure_ascii=False)

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()

        # ✅ evitar duplicado inmediato (misma address + manzent, último registro)
        cur.execute("""
            SELECT id
            FROM search_log
            WHERE lower(address)=lower(?) AND ifnull(manzent,'')=ifnull(?, '')
            ORDER BY id DESC
            LIMIT 1
        """, (address, manzent))
        row = cur.fetchone()
        if row:
            return  # no guardes duplicado inmediato

        cur.execute("""
            INSERT INTO search_log (
                created_at, address, formatted, lat, lng,
                manzent, comuna, distrito,
                polygon_geojson, polygon_bbox, props_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            created_at, address, formatted, lat, lng,
            manzent, comuna, distrito,
            polygon_geojson, polygon_bbox, props_json
        ))
        conn.commit()


@app.route("/api/geocode/")
def geocode():
    address = request.args.get("address")
    if not address:
        return jsonify({"error": "address required"}), 400

    # 1) Nominatim
    url = "https://nominatim.openstreetmap.org/search"
    params = {"q": f"{address}, Chile", "format": "json", "limit": 1}
    headers = {"User-Agent": "ValeskaSIG/1.0 (valeleiva@pythonanywhere.com)"}

    r = requests.get(url, params=params, headers=headers, timeout=20)
    data = r.json()
    if not data:
        return jsonify({"error": "not found"}), 404

    lat = float(data[0]["lat"])
    lng = float(data[0]["lon"])
    display = data[0]["display_name"]

    # 2) buscar manzana (con polígono si tu spatial.py lo entrega)
    manzana_data = buscar_manzana(lat, lng)  # None o {props, feature, bbox}

    # 3) guardar en BD
    try:
        log_search(address=address, formatted=display, lat=lat, lng=lng, manzana_data=manzana_data)
    except Exception as e:
        # no rompemos el geocode si falla el log
        print("LOG ERROR:", e)

    # 4) responder al frontend
    return jsonify({
        "direccion": display,
        "lat": lat,
        "lng": lng,
        "manzana": (manzana_data["props"] if manzana_data else None),
        "manzana_feature": (manzana_data["feature"] if manzana_data else None),
        "bbox": (manzana_data["bbox"] if manzana_data else None)
    })


@app.route("/api/searches/")
def searches():
    limit = request.args.get("limit", "50")
    try:
        limit = max(1, min(int(limit), 500))
    except Exception:
        limit = 50

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("""
            SELECT *
            FROM search_log
            ORDER BY id DESC
            LIMIT ?
        """, (limit,))
        rows = [dict(r) for r in cur.fetchall()]

    # opcional: parsear JSON para que venga lindo
    for r in rows:
        if r.get("polygon_geojson"):
            try:
                r["polygon_geojson"] = json.loads(r["polygon_geojson"])
            except Exception:
                pass
        if r.get("props_json"):
            try:
                r["props_json"] = json.loads(r["props_json"])
            except Exception:
                pass

    return jsonify(rows)
