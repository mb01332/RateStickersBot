# RateStickersBot - main.py - Render Free Webhook version
# python-telegram-bot[webhooks]==20.7
import os, json, re, html, random, time, asyncio, hashlib, base64
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultArticle, InputTextMessageContent
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters, InlineQueryHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))
BOT_USERNAME = os.environ.get("BOT_USERNAME", "RateStickersBot").strip().lstrip("@").strip() or "RateStickersBot"
DATA_FILE = "ratings.json"
BACKUP_FILE = "ratings_backup.json"
PAGE_SIZE = 10
PORT = int(os.environ.get("PORT", 10000))
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")

_save_counter = 0
_save_lock = asyncio.Lock()

ADULT_TAGS = [
    "18+", "18 only", "18+ only", "18 and over", "18 and up",
    "nsfw", "not safe for work",
    "adult", "porn", "xxx", "hentai",
    "lewd", "sexy", "erotic", "nude", "nudes",
]

def has_age_tag(title=""):
    return any(t in title.lower() for t in ADULT_TAGS)

def decide_category(title, picked):
    if has_age_tag(title) or picked == "adult":
        return "adult"
    return "general"

def make_key(mode, cat="all", sub="all", query="", include_adult=False, uid=""):
    payload = {"m": mode, "c": cat, "s": sub, "q": query, "a": include_adult, "u": str(uid)}
    b = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return b

def decode_key(token):
    try:
        pad = "=" * (-len(token) % 4)
        return json.loads(base64.urlsafe_b64decode(token + pad).decode())
    except Exception:
        return {"m": "top", "c": "all", "s": "all", "q": "", "a": False, "u": ""}

def load_data():
    raw = None
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE) as f: raw = json.load(f)
        except: pass
    if raw is None and os.path.exists(BACKUP_FILE):
        try:
            with open(BACKUP_FILE) as f: raw = json.load(f)
        except: pass
    if not raw:
        return {"packs": {}, "favorites": {}, "ratings": {}, "banned": [], "adult_confirmed": [], "add_times": {}, "short_map": {}, "categories": ["general", "adult"], "subcategories": ["Funny", "Cute", "Anime", "Memes", "Other"]}
    ratings = raw.get("ratings", {})
    if ratings and any("|" in k for k in list(ratings.keys())[:20]):
        new_ratings = {}
        for k, v in ratings.items():
            if "|" in k:
                pid, uid = k.rsplit("|", 1)
                new_ratings.setdefault(pid, {})[str(uid)] = v
            else:
                new_ratings[k] = v
        raw["ratings"] = new_ratings
    for p in raw.get("packs", {}).values():
        p.setdefault("added_at", 0)
        p.setdefault("type", "Static")
    for k in ["packs","favorites","ratings","banned","adult_confirmed","add_times","short_map"]:
        raw.setdefault(k, {} if k in ("packs","favorites","ratings","add_times","short_map") else [])
    raw.setdefault("categories", ["general", "adult"])
    raw.setdefault("subcategories", ["Funny", "Cute", "Anime", "Memes", "Other"])
    for c in ["general", "adult"]:
        if c not in raw["categories"]:
            raw["categories"].append(c)
    return raw

data = load_data()

def get_categories():
    cats = data.get("categories", ["general", "adult"])
    rest = sorted([c for c in cats if c not in ("general", "adult")])
    out = []
    if "general" in cats: out.append("general")
    if "adult" in cats: out.append("adult")
    out += rest
    return out

def get_subcategories():
    return data.get("subcategories", ["Funny", "Cute", "Anime", "Memes", "Other"])

class Store:
    def __init__(self, d):
        self.d = d
    def get_pack(self, pid):
        return self.d["packs"].get(pid)
    def get_ratings(self, pid):
        return self.d["ratings"].get(pid, {})
    def rate(self, pid, uid, stars):
        self.d["ratings"].setdefault(pid, {})[str(uid)] = stars
    def fav_toggle(self, pid, uid):
        favs = self.d["favorites"].setdefault(str(uid), [])
        if pid in favs:
            favs.remove(pid); return False
        favs.append(pid); return True
    def get_or_create_short(self, pid):
        sm = self.d.setdefault("short_map", {})
        for short, mapped_pid in sm.items():
            if mapped_pid == pid:
                return short
        length = 8
        while True:
            short = hashlib.sha256(pid.encode()).hexdigest()[:length]
            if short not in sm:
                sm[short] = pid
                return short
            if sm[short] == pid:
                return short
            length += 2
            if length > 20:
                short = hashlib.sha256((pid + str(time.time())).encode()).hexdigest()[:12]
                sm[short] = pid
                return short
    def pid_from_short(self, short):
        return self.d.get("short_map", {}).get(short)
    def add_pack(self, pid, title, url, category, subcategory, ptype, added_by, added_at):
        existing = self.d["packs"].get(pid)
        hidden = existing.get("hidden", False) if existing else False
        reports = existing.get("reports", 0) if existing else 0
        self.d["packs"][pid] = {
            "title": title, "url": url, "category": category,
            "subcategory": subcategory, "type": ptype,
            "added_by": added_by, "reports": reports,
            "hidden": hidden, "added_at": existing.get("added_at", added_at) if existing else added_at,
        }
        self.get_or_create_short(pid)
        return self.d["packs"][pid]
    def report(self, pid):
        p = self.d["packs"].get(pid)
        if not p: return None
        p["reports"] = p.get("reports", 0) + 1
        if p["reports"] >= 3: p["hidden"] = True
        return p
    def unhide(self, pid):
        p = self.d["packs"].get(pid)
        if not p: return False
        p["hidden"] = False; p["reports"] = 0
        return True
    def delete_pack(self, pid):
        if pid not in self.d["packs"]: return False
        del self.d["packs"][pid]
        self.d["ratings"].pop(pid, None)
        for u in list(self.d["favorites"].keys()):
            if pid in self.d["favorites"][u]:
                self.d["favorites"][u].remove(pid)
        for s in [k for k, v in self.d.get("short_map", {}).items() if v == pid]:
            del self.d["short_map"][s]
        return True
    def ban(self, uid):
        uid = int(uid)
        if uid not in self.d["banned"]:
            self.d["banned"].append(uid)
        return True
    def add_category(self, name):
        name = name.lower().strip()
        if not name or " " in name: return None
        cats = self.d.setdefault("categories", ["general", "adult"])
        if name in cats: return False
        cats.append(name)
        return True
    def del_category(self, name):
        name = name.lower().strip()
        if name in ("general", "adult"): return "protected"
        cats = self.d.get("categories", [])
        if name not in cats: return "notfound"
        count = sum(1 for v in self.d["packs"].values() if v.get("category") == name)
        if count > 0: return f"has_packs:{count}"
        cats.remove(name)
        return True
    def rename_category(self, old, new):
        old = old.lower().strip(); new = new.lower().strip()
        if not new or " " in new: return None
        cats = self.d.get("categories", [])
        if old not in cats: return "notfound"
        if new in cats: return "exists"
        cats[cats.index(old)] = new
        updated = 0
        for v in self.d["packs"].values():
            if v.get("category") == old:
                v["category"] = new; updated += 1
        return updated
    def add_subcategory(self, name):
        name = name.strip().capitalize()
        if not name or " " in name: return None
        subs = self.d.setdefault("subcategories", [])
        if name in subs: return False
        subs.append(name)
        return True
    def del_subcategory(self, name):
        name = name.strip().capitalize()
        subs = self.d.get("subcategories", [])
        if name not in subs: return "notfound"
        count = sum(1 for v in self.d["packs"].values() if v.get("subcategory") == name)
        if count > 0: return f"has_packs:{count}"
        subs.remove(name)
        return True
    def rename_subcategory(self, old, new):
        old = old.strip().capitalize(); new = new.strip().capitalize()
        if not new or " " in new: return None
        subs = self.d.get("subcategories", [])
        if old not in subs: return "notfound"
        if new in subs: return "exists"
        subs[subs.index(old)] = new
        updated = 0
        for v in self.d["packs"].values():
            if v.get("subcategory") == old:
                v["subcategory"] = new; updated += 1
        return updated

store = Store(data)
for _pid in list(data["packs"].keys()):
    store.get_or_create_short(_pid)

def short_id(pid: str) -> str:
    return store.get_or_create_short(pid)

def pid_from_short(short: str):
    return store.pid_from_short(short)

def title_link(pid, where="list"):
    if where == "list":
        return f"https://t.me/{BOT_USERNAME}?start=pack_{short_id(pid)}"
    p = store.get_pack(pid)
    return p["url"] if p else f"https://t.me/{BOT_USERNAME}"

async def save_data_async():
    global _save_counter
    async with _save_lock:
        _save_counter += 1
        with open(DATA_FILE, "w") as f: json.dump(data, f, indent=2)
        if _save_counter % 10 == 0:
            with open(BACKUP_FILE, "w") as f: json.dump(data, f, indent=2)

def save_data_sync():
    with open(DATA_FILE, "w") as f: json.dump(data, f, indent=2)
    with open(BACKUP_FILE, "w") as f: json.dump(data, f, indent=2)

def get_ratings(pid):
    return store.get_ratings(pid)

def avg_rating(pid):
    vals = list(get_ratings(pid).values())
    return sum(vals)/len(vals) if vals else 0

def home_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📚 Browse", callback_data="browse"),
         InlineKeyboardButton("🔍 Search", callback_data="search")],
        [InlineKeyboardButton("🏆 Top", callback_data="top"),
         InlineKeyboardButton("❤️ Favorites", callback_data="favorites")],
        [InlineKeyboardButton("🎲 Random", callback_data="random"),
         InlineKeyboardButton("🆕 Newest", callback_data="newest")],
        [InlineKeyboardButton("📊 Stats", callback_data="stats"),
         InlineKeyboardButton("🔞 Adult", callback_data="adult")],
        [InlineKeyboardButton("📦 Add a pack", callback_data="add")],
    ])

def nav_kb(pagination_key, page, total_pages):
    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"page:{pagination_key}:{page-1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"page:{pagination_key}:{page+1}"))
    if nav: rows.append(nav)
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="back"),
                 InlineKeyboardButton("🏠 Home", callback_data="home")])
    return InlineKeyboardMarkup(rows)

def back_home_kb(extra=[]):
    rows = extra + [[InlineKeyboardButton("⬅️ Back", callback_data="back"),
                     InlineKeyboardButton("🏠 Home", callback_data="home")]]
    return InlineKeyboardMarkup(rows)

def is_fav(uid, pid):
    return pid in data["favorites"].get(str(uid), [])

def pack_kb(pack_id, uid, show_back_to_list=False):
    s = short_id(pack_id)
    fav_label = "🗑️ Remove from Favorites" if is_fav(uid, pack_id) else "❤️ Save to Favorites"
    rows = [
        [InlineKeyboardButton("⭐", callback_data=f"rate:{s}:1"),
         InlineKeyboardButton("⭐⭐", callback_data=f"rate:{s}:2"),
         InlineKeyboardButton("⭐⭐⭐", callback_data=f"rate:{s}:3"),
         InlineKeyboardButton("⭐⭐⭐⭐", callback_data=f"rate:{s}:4"),
         InlineKeyboardButton("⭐⭐⭐⭐⭐", callback_data=f"rate:{s}:5")],
        [InlineKeyboardButton(fav_label, callback_data=f"fav:{s}"),
         InlineKeyboardButton("↗️ Share", callback_data=f"share:{s}")],
        [InlineKeyboardButton("🚩 Report", callback_data=f"report:{s}"),
         InlineKeyboardButton("⬅️ Back", callback_data="back")],
    ]
    if show_back_to_list:
        rows.append([InlineKeyboardButton("⬅️ Back to list", callback_data="back_to_list")])
    return InlineKeyboardMarkup(rows)

def pack_text(pack_id):
    p = store.get_pack(pack_id)
    if not p: return None
    ratings = store.get_ratings(pack_id)
    count = len(ratings)
    avg = sum(ratings.values())/count if count else 0
    sub = f" • {p.get('subcategory','')}" if p.get('subcategory') else ""
    link = title_link(pack_id, where="detail")
    return f'<a href="{link}">{html.escape(p["title"])}</a>\n⭐ {avg:.1f} / 5 from {count} ratings\n📁 {p["category"]}{sub} • 🖼️ {p.get("type","Static")}'

def get_sorted_packs(mode, cat, sub=None, ctx=None, uid=None):
    packs = [(k,v) for k,v in data["packs"].items() if not v.get("hidden")]
    if cat != "all":
        packs = [(k,v) for k,v in packs if v["category"]==cat]
    if sub and sub != "all":
        packs = [(k,v) for k,v in packs if v.get("subcategory")==sub]
    if mode=="random" and cat=="all" and not sub:
        packs = [(k,v) for k,v in packs if v["category"]!="adult"]
    if mode=="top":
        packs.sort(key=lambda x: (avg_rating(x[0]), len(get_ratings(x[0])), x[1].get("added_at", 0)), reverse=True)
    elif mode=="newest":
        packs.sort(key=lambda x: x[1].get("added_at", 0), reverse=True)
    elif mode=="random":
        if ctx is not None:
            key = f"random:{cat}|{sub}"
            cached = ctx.user_data.get("random_order", {})
            if key in cached:
                order = cached[key]
                existing = [pid for pid, _ in packs]
                ordered = [pid for pid in order if pid in existing]
                ordered += [pid for pid in existing if pid not in ordered]
                return ordered
            ids = [k for k,_ in packs]
            random.shuffle(ids)
            if "random_order" not in ctx.user_data: ctx.user_data["random_order"] = {}
            ctx.user_data["random_order"][key] = ids
            return ids
        random.shuffle(packs)
        return [k for k,_ in packs]
    return [k for k,_ in packs]

async def show_ids(msg, ids, title, pagination_key, page, edit=False, ctx=None):
    if not ids:
        txt = "No packs yet. Add one!"
        if edit:
            try: await msg.edit_text(txt, reply_markup=back_home_kb())
            except: pass
        else:
            await msg.reply_text(txt, reply_markup=back_home_kb())
        return
    total_pages = (len(ids) + PAGE_SIZE - 1) // PAGE_SIZE
    page = max(0, min(page, total_pages-1))
    start = page * PAGE_SIZE
    chunk = ids[start:start+PAGE_SIZE]
    lines = [f"{title} — Page {page+1} of {total_pages}\n"]
    for i, pid in enumerate(chunk, start=1):
        p = store.get_pack(pid)
        if not p: continue
        ratings = store.get_ratings(pid)
        count = len(ratings)
        avg = sum(ratings.values())/count if count else 0
        deep = title_link(pid, where="list")
        lines.append(f"{i}. <a href=\"{deep}\">{html.escape(p['title'])}</a> — ⭐ {avg:.1f} ({count})")
    lines.append("\nTap a title to view details and rate.")
    text = "\n".join(lines)
    kb = nav_kb(pagination_key, page, total_pages)
    if ctx is not None:
        ctx.user_data["last_list"] = {"key": pagination_key, "title": title, "page": page, "ids": ids}
    if edit:
        try: await msg.edit_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
        except: pass
    else:
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

async def show_list_page(msg, ctx, mode, cat, page, edit=False, sub="all"):
    ids = get_sorted_packs(mode, cat, sub if sub != "all" else None, ctx=ctx, uid=None)
    titles = {"top": "🏆 Top", "newest": "🆕 Newest", "random": "🎲 Random"}.get(mode, "📚 Packs")
    if sub != "all":
        titles += f" • {sub}"
    key = make_key(mode, cat, sub)
    await show_ids(msg, ids, titles, key, page, edit=edit, ctx=ctx)

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid in data.get("banned", []):
        await update.message.reply_text("You are banned."); return
    if ctx.args and ctx.args[0].startswith("pack_"):
        short = ctx.args[0].replace("pack_", "", 1)
        pid = pid_from_short(short)
        p = store.get_pack(pid) if pid else None
        if not p:
            await update.message.reply_text("Pack not found.", reply_markup=home_kb()); return
        if p.get("hidden"):
            await update.message.reply_text("Pack not available.", reply_markup=home_kb()); return
        if p["category"] == "adult" and uid not in data.get("adult_confirmed", []):
            await update.message.reply_text("🔞 Adult - 18+ only. Are you 18+?",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("I'm 18+", callback_data="adult_yes")],
                    [InlineKeyboardButton("⬅️ Go back", callback_data="home")]]))
            return
        txt = pack_text(pid)
        if txt:
            show_back = "last_list" in ctx.user_data
            await update.message.reply_text(txt, parse_mode="HTML", reply_markup=pack_kb(pid, uid, show_back_to_list=show_back), disable_web_page_preview=True)
            return
        await update.message.reply_text("Pack not found.", reply_markup=home_kb()); return
    await update.message.reply_text("👋 Welcome to RateStickersBot!\n\nFind real Telegram sticker packs, rate them, and save your favourites.", reply_markup=home_kb())

async def help_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "1. Home - Browse, Search, Top, Favorites, Random, Newest, Stats, Adult, Add\n"
        "2. Find packs - Browse by category, Search, Top, Newest, Random - 10 per page, titles link to details\n"
        "3. Rate and Save - Tap a title in a list to open details, tap 1-5 stars, Save, Share. In details, tap title to open pack in Telegram\n"
        "4. Add a pack - Send a sticker or t.me/addstickers/... link, pick category + subcategory\n"
        "5. My Packs - Favorites, My ratings, Packs I added, Stats\n"
        "6. Adult - 18+ only. Age-tag auto-moves to Adult. Never in Top/Newest/Random/inline. Search Adult only in Adult section\n"
        "7. Report - Stolen / WrongCategory / Broken / Other. 3 reports = hidden\n"
        "8. Help - /help, /cancel to stop\n\nIn any chat: @RateStickersBot cat",
        reply_markup=back_home_kb())

async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text("Cancelled ✅", reply_markup=home_kb())

async def catalog(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await show_browse(update.message, ctx)
async def top_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await show_list_page(update.message, ctx, "top", "all", 0)
async def favorites_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await show_favorites(update.message, ctx, update.effective_user.id, 0, edit=False)
async def mypacks_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await show_mypacks(update.message, ctx, update.effective_user.id)

async def adult_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid in data.get("adult_confirmed", []):
        if update.callback_query:
            await show_list_page(update.callback_query.message, ctx, "top", "adult", 0, edit=True)
        else:
            await show_list_page(update.message, ctx, "top", "adult", 0)
        return
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("I'm 18+", callback_data="adult_yes")],
        [InlineKeyboardButton("🔍 Search Adult", callback_data="search_adult")],
        [InlineKeyboardButton("⬅️ Go back", callback_data="home")]])
    if update.callback_query:
        try: await update.callback_query.edit_message_text("🔞 Adult - 18+ only. Are you 18+?", reply_markup=kb)
        except: pass
    else:
        await update.message.reply_text("🔞 Adult - 18+ only. Are you 18+?", reply_markup=kb)

async def admin_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    await show_admin_panel(update.message, ctx, edit=False)

async def show_admin_panel(msg, ctx, edit=False):
    total = len(data["packs"])
    ratings = sum(len(v) for v in data["ratings"].values())
    flagged = sum(1 for p in data["packs"].values() if p.get("hidden") or p.get("reports",0)>0)
    txt = f"🛠️ Admin Panel\n\nPacks: {total} • Ratings: {ratings} • Flagged: {flagged}"
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🚩 Flagged Packs ({flagged})", callback_data="admin_flagged")],
        [InlineKeyboardButton(f"📁 Categories ({len(get_categories())})", callback_data="admin_cats"),
         InlineKeyboardButton(f"🏷️ Subcategories ({len(get_subcategories())})", callback_data="admin_subs")],
        [InlineKeyboardButton("📊 Stats", callback_data="admin_stats")],
        [InlineKeyboardButton("🏠 Home", callback_data="home")],
    ])
    if edit:
        try: await msg.edit_text(txt, reply_markup=kb)
        except: pass
    else:
        await msg.reply_text(txt, reply_markup=kb)

async def show_admin_flagged(msg, ctx, edit=True):
    flagged = [(k,p) for k,p in data["packs"].items() if p.get("hidden") or p.get("reports",0)>0]
    if not flagged:
        txt = "🚩 Flagged Packs\n\nNone - all clean ✅"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back to Admin", callback_data="admin_panel")]])
    else:
        lines = ["🚩 Flagged Packs\n"]
        rows = []
        for k,p in flagged[:10]:
            status = "HIDDEN" if p.get("hidden") else f"reports: {p.get('reports',0)}"
            lines.append(f"• {p['title']} — {status}")
            rows.append([
                InlineKeyboardButton(f"👁️ Unhide {p['title'][:15]}", callback_data=f"admin_unhide:{short_id(k)}"),
                InlineKeyboardButton(f"🗑️ Delete {p['title'][:15]}", callback_data=f"admin_delete:{short_id(k)}"),
            ])
        txt = "\n".join(lines)
        rows.append([InlineKeyboardButton("⬅️ Back to Admin", callback_data="admin_panel")])
        kb = InlineKeyboardMarkup(rows)
    if edit:
        try: await msg.edit_text(txt, reply_markup=kb)
        except: pass
    else:
        await msg.reply_text(txt, reply_markup=kb)

async def show_admin_cats(msg, ctx, edit=True):
    cats = get_categories()
    lines = ["📁 Categories\n"]
    rows = []
    for c in cats:
        count = sum(1 for v in data["packs"].values() if v.get("category")==c)
        prot = " [protected]" if c in ("general","adult") else ""
        lines.append(f"• {c} — {count} packs{prot}")
        rows.append([InlineKeyboardButton(f"{c} ({count})", callback_data=f"admin_cat:{c}")])
    rows.append([InlineKeyboardButton("➕ Add Category", callback_data="admin_addcat")])
    rows.append([InlineKeyboardButton("⬅️ Back to Admin", callback_data="admin_panel")])
    txt = "\n".join(lines) + "\n\nTap a category to Rename / Delete."
    if edit:
        try: await msg.edit_text(txt, reply_markup=InlineKeyboardMarkup(rows))
        except: pass
    else:
        await msg.reply_text(txt, reply_markup=InlineKeyboardMarkup(rows))

async def show_admin_subs(msg, ctx, edit=True):
    subs = get_subcategories()
    lines = ["🏷️ Subcategories\n"]
    rows = []
    for s in subs:
        count = sum(1 for v in data["packs"].values() if v.get("subcategory")==s)
        lines.append(f"• {s} — {count} packs")
        rows.append([InlineKeyboardButton(f"{s} ({count})", callback_data=f"admin_sub:{s}")])
    rows.append([InlineKeyboardButton("➕ Add Subcategory", callback_data="admin_addsub")])
    rows.append([InlineKeyboardButton("⬅️ Back to Admin", callback_data="admin_panel")])
    txt = "\n".join(lines) + "\n\nTap a subcategory to Rename / Delete."
    if edit:
        try: await msg.edit_text(txt, reply_markup=InlineKeyboardMarkup(rows))
        except: pass
    else:
        await msg.reply_text(txt, reply_markup=InlineKeyboardMarkup(rows))

async def show_admin_stats(msg, ctx, edit=True):
    total = len(data["packs"])
    ratings = sum(len(v) for v in data["ratings"].values())
    favs = sum(len(v) for v in data["favorites"].values())
    txt = f"📊 Admin Stats\n\nTotal packs: {total}\nTotal ratings: {ratings}\nTotal favorites: {favs}\nBanned users: {len(data.get('banned',[]))}\nCategories: {', '.join(get_categories())}\nSubcategories: {', '.join(get_subcategories())}"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back to Admin", callback_data="admin_panel")]])
    if edit:
        try: await msg.edit_text(txt, reply_markup=kb)
        except: pass
    else:
        await msg.reply_text(txt, reply_markup=kb)

async def unhide_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not ctx.args: await update.message.reply_text("Use: /unhide <pack_id>"); return
    pid = ctx.args[0]
    if store.unhide(pid):
        await save_data_async()
        await update.message.reply_text(f"Unhidden {pid} ✅")
    else: await update.message.reply_text("Not found.")

async def delete_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not ctx.args: await update.message.reply_text("Use: /delete <pack_id>"); return
    pid = ctx.args[0]
    if store.delete_pack(pid):
        await save_data_async()
        await update.message.reply_text(f"Deleted {pid} ✅")
    else: await update.message.reply_text("Not found.")

async def ban_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not ctx.args: await update.message.reply_text("Use: /ban <user_id>"); return
    try:
        uid = int(ctx.args[0])
        store.ban(uid)
        await save_data_async()
        await update.message.reply_text(f"Banned {uid} ✅")
    except: await update.message.reply_text("Invalid ID.")

async def listcats_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    cats = get_categories()
    subs = get_subcategories()
    txt = "📁 Categories:\n" + "\n".join([f"- {c} ({sum(1 for v in data['packs'].values() if v.get('category')==c)} packs)" for c in cats])
    txt += "\n\n🏷️ Subcategories:\n" + "\n".join([f"- {s} ({sum(1 for v in data['packs'].values() if v.get('subcategory')==s)} packs)" for s in subs])
    txt += "\n\nUse /admin panel or /addcat /delcat /renamecat /addsub /delsub /renamesub"
    await update.message.reply_text(txt)

async def addcat_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    if not ctx.args: await update.message.reply_text("Use: /addcat <name> - one word, e.g. /addcat gaming"); return
    res = store.add_category(ctx.args[0])
    if res is True:
        await save_data_async(); await update.message.reply_text(f"Added category {ctx.args[0].lower()} ✅")
    elif res is False: await update.message.reply_text("Category already exists.")
    else: await update.message.reply_text("Invalid name - one word, no spaces.")

async def delcat_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    if not ctx.args: await update.message.reply_text("Use: /delcat <name>"); return
    res = store.del_category(ctx.args[0])
    if res is True:
        await save_data_async(); await update.message.reply_text(f"Deleted category {ctx.args[0].lower()} ✅")
    elif res == "protected": await update.message.reply_text("Can't delete general or adult - they are protected.")
    elif res == "notfound": await update.message.reply_text("Category not found.")
    elif isinstance(res, str) and res.startswith("has_packs:"):
        n = res.split(":")[1]; await update.message.reply_text(f"Can't delete {ctx.args[0].lower()} - {n} packs still use it. Delete / move them first.")
    else: await update.message.reply_text("Could not delete.")

async def renamecat_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    if len(ctx.args) < 2: await update.message.reply_text("Use: /renamecat <old> <new>"); return
    res = store.rename_category(ctx.args[0], ctx.args[1])
    if isinstance(res, int):
        await save_data_async(); await update.message.reply_text(f"Renamed {ctx.args[0].lower()} → {ctx.args[1].lower()} ✅ - updated {res} packs")
    elif res == "notfound": await update.message.reply_text("Old category not found.")
    elif res == "exists": await update.message.reply_text("New category already exists.")
    else: await update.message.reply_text("Invalid new name - one word, no spaces.")

async def addsub_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    if not ctx.args: await update.message.reply_text("Use: /addsub <name> - one word, e.g. /addsub Gaming"); return
    res = store.add_subcategory(ctx.args[0])
    if res is True:
        await save_data_async(); await update.message.reply_text(f"Added subcategory {ctx.args[0].capitalize()} ✅")
    elif res is False: await update.message.reply_text("Subcategory already exists.")
    else: await update.message.reply_text("Invalid name - one word, no spaces.")

async def delsub_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    if not ctx.args: await update.message.reply_text("Use: /delsub <name>"); return
    res = store.del_subcategory(ctx.args[0])
    if res is True:
        await save_data_async(); await update.message.reply_text(f"Deleted subcategory {ctx.args[0].capitalize()} ✅")
    elif res == "notfound": await update.message.reply_text("Subcategory not found.")
    elif isinstance(res, str) and res.startswith("has_packs:"):
        n = res.split(":")[1]; await update.message.reply_text(f"Can't delete {ctx.args[0].capitalize()} - {n} packs still use it.")
    else: await update.message.reply_text("Could not delete.")

async def renamesub_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Admin only."); return
    if len(ctx.args) < 2: await update.message.reply_text("Use: /renamesub <old> <new>"); return
    res = store.rename_subcategory(ctx.args[0], ctx.args[1])
    if isinstance(res, int):
        await save_data_async(); await update.message.reply_text(f"Renamed {ctx.args[0].capitalize()} → {ctx.args[1].capitalize()} ✅ - updated {res} packs")
    elif res == "notfound": await update.message.reply_text("Old subcategory not found.")
    elif res == "exists": await update.message.reply_text("New subcategory already exists.")
    else: await update.message.reply_text("Invalid new name - one word, no spaces.")

async def show_browse(msg, ctx):
    cats = get_categories()
    subs = get_subcategories()
    rows = []
    for i in range(0, len(cats), 2):
        chunk = cats[i:i+2]
        rows.append([InlineKeyboardButton(c.capitalize(), callback_data=f"cat:{c}") for c in chunk])
    rows.append([InlineKeyboardButton("All", callback_data="cat:all")])
    for i in range(0, len(subs), 2):
        chunk = subs[i:i+2]
        rows.append([InlineKeyboardButton(s, callback_data=f"sub:{s}") for s in chunk])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="back"),
                 InlineKeyboardButton("🏠 Home", callback_data="home")])
    await msg.reply_text("📚 Browse - Pick a section:", reply_markup=InlineKeyboardMarkup(rows))

async def show_favorites(msg, ctx, uid, page=0, edit=False):
    favs = [pid for pid in data["favorites"].get(str(uid), []) if pid in data["packs"] and not data["packs"][pid].get("hidden")]
    key = make_key("favorites", str(uid), "all")
    await show_ids(msg, favs, "❤️ Favorites", key, page, edit=edit, ctx=ctx)

async def show_mypacks(msg, ctx, uid):
    await msg.reply_text("📦 My Packs\n\n❤️ Favorites - your saved packs\n⭐ My ratings - packs you rated\n📦 Packs I added - packs you added\n📊 Stats - your numbers",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❤️ Favorites", callback_data="favorites")],
            [InlineKeyboardButton("⭐ My ratings", callback_data="myratings")],
            [InlineKeyboardButton("📦 Packs I added", callback_data="myadded")],
            [InlineKeyboardButton("📊 Stats", callback_data="stats")],
            [InlineKeyboardButton("⬅️ Back", callback_data="back"),
             InlineKeyboardButton("🏠 Home", callback_data="home")]]))

async def fetch_real_title(ctx, set_name):
    try:
        s = await ctx.bot.get_sticker_set(set_name)
        if getattr(s, "is_video", False): ptype = "Video"
        elif getattr(s, "is_animated", False): ptype = "Animated"
        else: ptype = "Static"
        return s.title, ptype
    except Exception:
        return None, None

async def on_sticker(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id in data.get("banned", []): return
    st = update.message.sticker
    if not st.set_name:
        await update.message.reply_text("Send a sticker from a pack, or a t.me/addstickers/... link."); return
    await start_add(update, ctx, st.set_name)

async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id in data.get("banned", []): return
    if ctx.user_data.get("waiting_admin") and update.effective_user.id == ADMIN_ID:
        wa = ctx.user_data.pop("waiting_admin")
        txt_admin = update.message.text.strip()
        if wa["type"] == "addcat":
            res = store.add_category(txt_admin)
            if res is True:
                await save_data_async(); await update.message.reply_text(f"Added category {txt_admin.lower()} ✅")
            else: await update.message.reply_text("Already exists / invalid - one word, no spaces.")
        elif wa["type"] == "addsub":
            res = store.add_subcategory(txt_admin)
            if res is True:
                await save_data_async(); await update.message.reply_text(f"Added subcategory {txt_admin.capitalize()} ✅")
            else: await update.message.reply_text("Already exists / invalid.")
        elif wa["type"] == "renamecat":
            res = store.rename_category(wa["old"], txt_admin)
            if isinstance(res, int):
                await save_data_async(); await update.message.reply_text(f"Renamed {wa['old']} → {txt_admin.lower()} ✅ - {res} packs updated")
            else: await update.message.reply_text("Rename failed - check name.")
        elif wa["type"] == "renamesub":
            res = store.rename_subcategory(wa["old"], txt_admin)
            if isinstance(res, int):
                await save_data_async(); await update.message.reply_text(f"Renamed {wa['old']} → {txt_admin.capitalize()} ✅ - {res} packs updated")
            else: await update.message.reply_text("Rename failed.")
        await show_admin_panel(update.message, ctx, edit=False)
        return
    txt = update.message.text.strip()
    m = re.search(r"addstickers/([A-Za-z0-9_]+)", txt)
    if m:
        ctx.user_data.pop("waiting_search", None)
        await start_add(update, ctx, m.group(1)); return
    if ctx.user_data.get("waiting_search"):
        mode_search = ctx.user_data.pop("waiting_search")
        include_adult = (mode_search == "adult")
        if include_adult and update.effective_user.id not in data.get("adult_confirmed", []):
            await update.message.reply_text("🔞 Adult search needs 18+ confirmation. Tap Adult first.", reply_markup=back_home_kb()); return
        if include_adult:
            found = [k for k,v in data["packs"].items() if txt.lower() in v["title"].lower() and v["category"]=="adult" and not v.get("hidden")]
            title = f"🔍 Search Adult: {txt}"
        else:
            found = [k for k,v in data["packs"].items() if txt.lower() in v["title"].lower() and v["category"]!="adult" and not v.get("hidden")]
            title = f"🔍 Search: {txt}"
        key = make_key("search", "search", "all", query=txt, include_adult=include_adult)
        await show_ids(update.message, found, title, key, 0, ctx=ctx)
        return
    await update.message.reply_text("Send a sticker, or a t.me/addstickers/... link.", reply_markup=home_kb())

async def start_add(update, ctx, set_name):
    title, ptype = await fetch_real_title(ctx, set_name)
    if title is None:
        await update.message.reply_text("Couldn't find that pack. Check the link and try again.", reply_markup=back_home_kb()); return
    ctx.user_data["pending_pack"] = {"set_name": set_name, "title": title, "type": ptype}
    cats = get_categories()
    rows = []
    for i in range(0, len(cats), 2):
        chunk = cats[i:i+2]
        rows.append([InlineKeyboardButton(c.capitalize(), callback_data=f"addcat:{c}") for c in chunk])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="back"),
                 InlineKeyboardButton("❌ Cancel", callback_data="cancel_add")])
    await update.message.reply_text(f"Adding: {title}\nPick a category:", reply_markup=InlineKeyboardMarkup(rows))

async def handle_rate(q, uid, d):
    _, short, stars = d.split(":"); stars=int(stars)
    pid = pid_from_short(short)
    if not pid: await q.answer("Pack not found."); return
    p = store.get_pack(pid)
    if not p or p.get("hidden"):
        await q.answer("This pack is hidden."); return
    store.rate(pid, uid, stars)
    await save_data_async()
    txt = pack_text(pid)
    if txt:
        await q.edit_message_text(txt, parse_mode="HTML", reply_markup=pack_kb(pid, uid), disable_web_page_preview=True)

async def handle_fav(q, uid, d):
    short = d.split(":")[1]
    pid = pid_from_short(short)
    if not pid: await q.answer("Pack not found."); return
    p = store.get_pack(pid)
    if not p or p.get("hidden"):
        await q.answer("This pack is hidden."); return
    added = store.fav_toggle(pid, uid)
    await q.answer("Saved ❤️" if added else "Removed 🗑️")
    await save_data_async()
    txt = pack_text(pid)
    if txt:
        await q.edit_message_text(txt, parse_mode="HTML", reply_markup=pack_kb(pid, uid), disable_web_page_preview=True)

async def handle_report(q, uid, d):
    if d.startswith("report:"):
        short = d.split(":")[1]
        pid = pid_from_short(short)
        if not pid: await q.answer("Pack not found."); return
        p = store.get_pack(pid)
        if not p: await q.answer("Pack not found."); return
        await q.edit_message_text(f"🚩 Report pack: {p['title']}\nWhy?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Stolen", callback_data=f"do_report:{short}:stolen")],
                [InlineKeyboardButton("WrongCategory", callback_data=f"do_report:{short}:wrong")],
                [InlineKeyboardButton("Broken", callback_data=f"do_report:{short}:broken")],
                [InlineKeyboardButton("Other", callback_data=f"do_report:{short}:other")]]))
        return
    if d.startswith("do_report:"):
        _, short, _ = d.split(":")
        pid = pid_from_short(short)
        if not pid: await q.answer("Pack not found."); return
        p = store.report(pid)
        if not p: await q.answer("Pack not found."); return
        await save_data_async()
        await q.edit_message_text("Thanks, reported.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ Back to pack", callback_data=f"back_to:{short}")],
                [InlineKeyboardButton("🏠 Home", callback_data="home")]]))
        return

async def handle_add(q, ctx, uid, d):
    if d.startswith("addcat:"):
        picked = d.split(":")[1]
        ctx.user_data["pending_category"] = picked
        subs = get_subcategories()
        rows = []
        for i in range(0, len(subs), 2):
            chunk = subs[i:i+2]
            rows.append([InlineKeyboardButton(s, callback_data=f"addsub:{s}") for s in chunk])
        rows.append([InlineKeyboardButton("⬅️ Back", callback_data="back"),
                     InlineKeyboardButton("❌ Cancel", callback_data="cancel_add")])
        await q.edit_message_text("Pick a subcategory:", reply_markup=InlineKeyboardMarkup(rows))
        return
    if d.startswith("addsub:"):
        sub = d.split(":")[1]
        picked = ctx.user_data.get("pending_category", "general")
        pend = ctx.user_data.get("pending_pack")
        if not pend: await q.edit_message_text("Send a sticker first.", reply_markup=home_kb()); return
        now = time.time()
        times = data["add_times"].get(str(uid), [])
        times = [t for t in times if now - t < 3600]
        if len(times) >= 5:
            await q.edit_message_text("Slow down — max 5 packs per hour. Try again later.", reply_markup=back_home_kb()); return
        times.append(now)
        data["add_times"][str(uid)] = times
        final_cat = decide_category(pend["title"], picked)
        pid = pend["set_name"]
        url = f"https://t.me/addstickers/{pid}"
        store.add_pack(pid, pend["title"], url, final_cat, sub, pend.get("type","Static"), uid, now)
        await save_data_async()
        ctx.user_data.pop("pending_pack", None); ctx.user_data.pop("pending_category", None)
        extra = " - Moved to Adult because it has an age tag" if final_cat=="adult" and picked!="adult" else ""
        link = title_link(pid, where="detail")
        await q.edit_message_text(f'Pack Added: <a href="{link}">{html.escape(pend["title"])}</a>{extra}',
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Add another", callback_data="add")],
                [InlineKeyboardButton("🏠 Home", callback_data="home")]]))
        return

async def handle_my(q, uid, d, ctx):
    if d=="myadded":
        mine=[k for k,v in data["packs"].items() if v.get("added_by")==uid and not v.get("hidden")]
        key = make_key("myadded", str(uid), "all")
        await show_ids(q.message, mine, "📦 Packs I added", key, 0, edit=True, ctx=ctx); return
    if d=="myratings":
        mine=list({pid for pid, mp in data["ratings"].items() if str(uid) in mp and pid in data["packs"] and not data["packs"][pid].get("hidden")})
        key = make_key("myratings", str(uid), "all")
        await show_ids(q.message, mine, "⭐ My ratings", key, 0, edit=True, ctx=ctx); return

async def handle_nav(q, ctx, uid, d):
    if d=="home":
        await q.edit_message_text("👋 Welcome to RateStickersBot!\n\nFind real Telegram sticker packs, rate them, and save your favourites.", reply_markup=home_kb()); return True
    if d=="back":
        await q.edit_message_text("👋 Welcome to RateStickersBot!", reply_markup=home_kb()); return True
    if d=="back_to_list":
        last = ctx.user_data.get("last_list")
        if not last:
            await q.edit_message_text("No list to go back to.", reply_markup=home_kb()); return True
        await show_ids(q.message, last["ids"], last["title"], last["key"], last["page"], edit=True, ctx=ctx); return True
    if d=="cancel_add":
        ctx.user_data.clear(); await q.edit_message_text("Cancelled ✅", reply_markup=home_kb()); return True
    if d=="browse": await show_browse(q.message, ctx); return True
    if d=="search":
        ctx.user_data["waiting_search"]="all"; await q.edit_message_text("Type a word to search, e.g. cat", reply_markup=back_home_kb()); return True
    if d=="search_adult":
        ctx.user_data["waiting_search"]="adult"; await q.edit_message_text("Type a word to search Adult packs, e.g. cat", reply_markup=back_home_kb()); return True
    if d=="top": await show_list_page(q.message, ctx, "top", "all", 0, edit=True); return True
    if d=="newest": await show_list_page(q.message, ctx, "newest", "all", 0, edit=True); return True
    if d=="random":
        ctx.user_data.pop("random_order", None)
        await show_list_page(q.message, ctx, "random", "all", 0, edit=True); return True
    return False

async def handle_admin_panel(q, ctx, uid, d):
    if uid != ADMIN_ID: await q.answer("Admin only."); return
    if d == "admin_panel": await show_admin_panel(q.message, ctx, edit=True); return
    if d == "admin_flagged": await show_admin_flagged(q.message, ctx, edit=True); return
    if d == "admin_cats": await show_admin_cats(q.message, ctx, edit=True); return
    if d == "admin_subs": await show_admin_subs(q.message, ctx, edit=True); return
    if d == "admin_stats": await show_admin_stats(q.message, ctx, edit=True); return
    if d.startswith("admin_unhide:"):
        pid = pid_from_short(d.split(":")[1])
        if pid and store.unhide(pid):
            await save_data_async(); await q.answer("Unhidden ✅")
            await show_admin_flagged(q.message, ctx, edit=True)
        return
    if d.startswith("admin_delete:"):
        pid = pid_from_short(d.split(":")[1])
        if pid:
            p = store.get_pack(pid)
            await q.edit_message_text(f"Delete '{p['title']}'?\nThis can't be undone.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ Yes, delete", callback_data=f"admin_confirm_delete:{d.split(':')[1]}")],
                    [InlineKeyboardButton("❌ Cancel", callback_data="admin_flagged")]]))
        return
    if d.startswith("admin_confirm_delete:"):
        pid = pid_from_short(d.split(":")[1])
        if pid and store.delete_pack(pid):
            await save_data_async(); await q.answer("Deleted ✅")
            await show_admin_flagged(q.message, ctx, edit=True)
        return
    if d == "admin_addcat":
        ctx.user_data["waiting_admin"] = {"type": "addcat"}
        await q.edit_message_text("Send new category name - one word, e.g. gaming", reply_markup=back_home_kb()); return
    if d == "admin_addsub":
        ctx.user_data["waiting_admin"] = {"type": "addsub"}
        await q.edit_message_text("Send new subcategory name - one word, e.g. Gaming", reply_markup=back_home_kb()); return
    if d.startswith("admin_cat:"):
        cat = d.split(":", 1)[1]
        count = sum(1 for v in data["packs"].values() if v.get("category")==cat)
        await q.edit_message_text(f"📁 {cat} — {count} packs",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✏️ Rename", callback_data=f"admin_renamecat:{cat}")],
                [InlineKeyboardButton("🗑️ Delete", callback_data=f"admin_delcat:{cat}")],
                [InlineKeyboardButton("⬅️ Back", callback_data="admin_cats")]]))
        return
    if d.startswith("admin_sub:"):
        sub = d.split(":", 1)[1]
        count = sum(1 for v in data["packs"].values() if v.get("subcategory")==sub)
        await q.edit_message_text(f"🏷️ {sub} — {count} packs",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✏️ Rename", callback_data=f"admin_renamesub:{sub}")],
                [InlineKeyboardButton("🗑️ Delete", callback_data=f"admin_delsub:{sub}")],
                [InlineKeyboardButton("⬅️ Back", callback_data="admin_subs")]]))
        return
    if d.startswith("admin_renamecat:"):
        old = d.split(":", 1)[1]
        ctx.user_data["waiting_admin"] = {"type": "renamecat", "old": old}
        await q.edit_message_text(f"Send new name for '{old}':", reply_markup=back_home_kb()); return
    if d.startswith("admin_renamesub:"):
        old = d.split(":", 1)[1]
        ctx.user_data["waiting_admin"] = {"type": "renamesub", "old": old}
        await q.edit_message_text(f"Send new name for '{old}':", reply_markup=back_home_kb()); return
    if d.startswith("admin_delcat:"):
        cat = d.split(":", 1)[1]
        count = sum(1 for v in data["packs"].values() if v.get("category")==cat)
        if cat in ("general","adult"):
            await q.answer("Protected - can't delete."); return
        if count > 0:
            await q.edit_message_text(f"Can't delete '{cat}' - {count} packs still use it. Delete / move them first.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="admin_cats")]])); return
        await q.edit_message_text(f"Delete category '{cat}'?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Yes", callback_data=f"admin_confirm_delcat:{cat}")],
                [InlineKeyboardButton("❌ Cancel", callback_data="admin_cats")]]))
        return
    if d.startswith("admin_confirm_delcat:"):
        cat = d.split(":", 1)[1]
        res = store.del_category(cat)
        if res is True:
            await save_data_async(); await q.answer("Deleted ✅")
        await show_admin_cats(q.message, ctx, edit=True); return
    if d.startswith("admin_delsub:"):
        sub = d.split(":", 1)[1]
        count = sum(1 for v in data["packs"].values() if v.get("subcategory")==sub)
        if count > 0:
            await q.edit_message_text(f"Can't delete '{sub}' - {count} packs still use it.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="admin_subs")]])); return
        await q.edit_message_text(f"Delete subcategory '{sub}'?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Yes", callback_data=f"admin_confirm_delsub:{sub}")],
                [InlineKeyboardButton("❌ Cancel", callback_data="admin_subs")]]))
        return
    if d.startswith("admin_confirm_delsub:"):
        sub = d.split(":", 1)[1]
        res = store.del_subcategory(sub)
        if res is True:
            await save_data_async(); await q.answer("Deleted ✅")
        await show_admin_subs(q.message, ctx, edit=True); return

async def handle_list_pagination(q, ctx, uid, d):
    try:
        _, token, page_s = d.rsplit(":", 2)
        page = int(page_s)
        info = decode_key(token)
    except Exception:
        return
    mode = info.get("m"); cat = info.get("c", "all"); sub = info.get("s", "all"); query = info.get("q", ""); include_adult = info.get("a", False)
    if mode == "search":
        if include_adult:
            if uid not in data.get("adult_confirmed", []):
                await q.answer("Adult search needs 18+."); return
            found = [k for k,v in data["packs"].items() if query.lower() in v["title"].lower() and v["category"]=="adult" and not v.get("hidden")]
            title = f"🔍 Search Adult: {query}"
        else:
            found = [k for k,v in data["packs"].items() if query.lower() in v["title"].lower() and v["category"]!="adult" and not v.get("hidden")]
            title = f"🔍 Search: {query}"
        key = make_key("search", "search", "all", query=query, include_adult=include_adult)
        await show_ids(q.message, found, title, key, page, edit=True, ctx=ctx); return
    if mode == "favorites":
        await show_favorites(q.message, ctx, uid, page, edit=True); return
    if mode == "myadded":
        mine=[k for k,v in data["packs"].items() if v.get("added_by")==uid and not v.get("hidden")]
        key = make_key("myadded", str(uid), "all")
        await show_ids(q.message, mine, "📦 Packs I added", key, page, edit=True, ctx=ctx); return
    if mode == "myratings":
        mine=list({pid for pid, mp in data["ratings"].items() if str(uid) in mp and pid in data["packs"]})
        key = make_key("myratings", str(uid), "all")
        await show_ids(q.message, mine, "⭐ My ratings", key, page, edit=True, ctx=ctx); return
    await show_list_page(q.message, ctx, mode, cat, page, edit=True, sub=sub)

async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    d = q.data; uid = update.effective_user.id
    if uid in data.get("banned", []):
        await q.answer("You are banned."); return
    if d=="noop": return
    if d.startswith("admin_") or d == "admin_panel":
        await handle_admin_panel(q, ctx, uid, d); return
    if await handle_nav(q, ctx, uid, d): return
    if d.startswith("page:"):
        await handle_list_pagination(q, ctx, uid, d); return
    if d=="favorites": await show_favorites(q.message, ctx, uid, 0, edit=True); return
    if d=="mypacks": await show_mypacks(q.message, ctx, uid); return
    if d in ("myadded","myratings"): await handle_my(q, uid, d, ctx); return
    if d=="stats":
        packs_added=len([v for v in data["packs"].values() if v.get("added_by")==uid])
        rated=len([1 for mp in data["ratings"].values() if str(uid) in mp])
        favs=len(data["favorites"].get(str(uid),[]))
        await q.edit_message_text(f"📊 Stats\n\nPacks added: {packs_added}\nPacks rated: {rated}\nFavorites: {favs}", reply_markup=back_home_kb()); return
    if d=="adult": await adult_cmd(update, ctx); return
    if d=="adult_yes":
        if uid not in data["adult_confirmed"]: data["adult_confirmed"].append(uid); await save_data_async()
        await show_list_page(q.message, ctx, "top", "adult", 0, edit=True); return
    if d=="add":
        await q.edit_message_text("📦 Add a pack - Send a sticker, or a t.me/addstickers/... link.", reply_markup=back_home_kb()); return
    if d.startswith("addcat:") or d.startswith("addsub:"):
        await handle_add(q, ctx, uid, d); return
    if d.startswith("cat:"):
        await show_list_page(q.message, ctx, "top", d.split(":")[1], 0, edit=True); return
    if d.startswith("sub:"):
        sub = d.split(":")[1]
        await show_list_page(q.message, ctx, "top", "all", 0, edit=True, sub=sub); return
    if d.startswith("rate:"): await handle_rate(q, uid, d); return
    if d.startswith("fav:"): await handle_fav(q, uid, d); return
    if d.startswith("share:"):
        short = d.split(":")[1]; pid = pid_from_short(short)
        p = store.get_pack(pid) if pid else None
        if p: await q.message.reply_text(f'Share: {p["title"]} - {p["url"]}')
        return
    if d.startswith("report:") or d.startswith("do_report:"):
        await handle_report(q, uid, d); return
    if d.startswith("back_to:"):
        short = d.split(":")[1]; pid = pid_from_short(short)
        txt = pack_text(pid) if pid else None
        if txt:
            await q.edit_message_text(txt, parse_mode="HTML", reply_markup=pack_kb(pid, uid), disable_web_page_preview=True)
        return

async def on_inline(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.inline_query.from_user.id in data.get("banned", []):
        await update.inline_query.answer([], cache_time=0); return
    query = update.inline_query.query.lower()
    results = []
    for pid, p in data["packs"].items():
        if p["category"]=="adult" or p.get("hidden"): continue
        if query and query not in p["title"].lower(): continue
        results.append(InlineQueryResultArticle(id=short_id(pid), title=p["title"], input_message_content=InputTextMessageContent(f'{p["title"]} - {p["url"]}')))
        if len(results)>=20: break
    await update.inline_query.answer(results, cache_time=0)

async def post_init(app):
    global BOT_USERNAME
    try:
        me = await app.bot.get_me()
        if me.username:
            BOT_USERNAME = me.username
    except Exception:
        pass

def main():
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("catalog", catalog))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CommandHandler("favorites", favorites_cmd))
    app.add_handler(CommandHandler("mypacks", mypacks_cmd))
    app.add_handler(CommandHandler("adult", adult_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("unhide", unhide_cmd))
    app.add_handler(CommandHandler("delete", delete_cmd))
    app.add_handler(CommandHandler("ban", ban_cmd))
    app.add_handler(CommandHandler("listcats", listcats_cmd))
    app.add_handler(CommandHandler("addcat", addcat_cmd))
    app.add_handler(CommandHandler("delcat", delcat_cmd))
    app.add_handler(CommandHandler("renamecat", renamecat_cmd))
    app.add_handler(CommandHandler("addsub", addsub_cmd))
    app.add_handler(CommandHandler("delsub", delsub_cmd))
    app.add_handler(CommandHandler("renamesub", renamesub_cmd))
    app.add_handler(MessageHandler(filters.Sticker.ALL, on_sticker))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(InlineQueryHandler(on_inline))

    if RENDER_URL:
        webhook_url = f"{RENDER_URL}/{BOT_TOKEN}"
        print(f"RateStickersBot webhook running... {webhook_url}")
        app.run_webhook(listen="0.0.0.0", port=PORT, url_path=BOT_TOKEN, webhook_url=webhook_url, allowed_updates=Update.ALL_TYPES)
    else:
        print("RateStickersBot running in polling mode (local)...")
        app.run_polling()

if __name__=="__main__":
    main()
