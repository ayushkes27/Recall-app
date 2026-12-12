import datetime
import hashlib
import json
import os
import re

import streamlit as st
from google import genai
from google.genai import types

MODEL_NAME = "gemini-2.5-flash"   # if Gemini says the model is not found, change this to a current model name
LOCAL_FILE = "data.json"          # used when no Google Sheet is set up
DEMO_EMAIL = "demo@recall.app"
DEMO_PASSWORD = "demo1234"

USER_HEADERS = ["email", "name", "salt", "pw_hash"]
NOTE_HEADERS = ["id", "email", "subject", "unit", "name", "notes", "text", "flowchart",
                "interval", "due", "last_studied", "questions_json"]


# =====================================================
# 1. STORAGE: Google Sheet if set up, otherwise a local file
# =====================================================
def sheet_configured():
    try:
        return "SHEET_ID" in st.secrets and "gcp_service_account" in st.secrets
    except Exception:
        return False


def get_sheet():
    import gspread
    gc = gspread.service_account_from_dict(dict(st.secrets["gcp_service_account"]))
    return gc.open_by_key(st.secrets["SHEET_ID"])


def read_local():
    if os.path.exists(LOCAL_FILE):
        with open(LOCAL_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def read_table(name):
    if sheet_configured():
        sh = get_sheet()
        try:
            ws = sh.worksheet(name)
        except Exception:
            ws = sh.add_worksheet(title=name, rows=500, cols=20)
        return ws.get_all_records()
    return read_local().get(name, [])


def write_table(name, rows, headers):
    if sheet_configured():
        sh = get_sheet()
        try:
            ws = sh.worksheet(name)
        except Exception:
            ws = sh.add_worksheet(title=name, rows=500, cols=20)
        values = [headers] + [["" if r.get(h) is None else str(r.get(h)) for h in headers] for r in rows]
        ws.clear()
        ws.update(range_name="A1", values=values)
        return
    data = read_local()
    data[name] = rows
    with open(LOCAL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_users():
    return read_table("users")


def save_users(users):
    write_table("users", users, USER_HEADERS)


def load_notes():
    notes = []
    for r in read_table("notes"):
        if not r.get("email"):
            continue
        notes.append({
            "id": int(r["id"]),
            "email": r["email"],
            "subject": r["subject"],
            "unit": r["unit"],
            "name": r["name"],
            "notes": r["notes"],
            "text": r["text"],
            "flowchart": r["flowchart"],
            "questions": json.loads(r["questions_json"] or "[]"),
            "interval": int(r["interval"] or 1),
            "due": r["due"],
            "last_studied": r.get("last_studied") or "",
        })
    return notes


def save_notes(notes):
    rows = []
    for n in notes:
        row = dict(n)
        row["questions_json"] = json.dumps(row.pop("questions"))
        rows.append(row)
    write_table("notes", rows, NOTE_HEADERS)


def next_id(notes):
    return max([n["id"] for n in notes], default=0) + 1


def today_str():
    return str(datetime.date.today())


# =====================================================
# 2. ACCOUNTS (sign up, log in)
# =====================================================
def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000).hex()


def sign_up(name, email, password):
    users = load_users()
    if any(u["email"] == email for u in users):
        return "An account with this email already exists."
    salt = os.urandom(16).hex()
    users.append({"email": email, "name": name, "salt": salt, "pw_hash": hash_password(password, salt)})
    save_users(users)
    return None


def log_in(email, password):
    for u in load_users():
        if u["email"] == email and u["pw_hash"] == hash_password(password, u["salt"]):
            return True
    return False


def start_session(email):
    name = next((u["name"] for u in load_users() if u["email"] == email), email)
    st.session_state["email"] = email
    st.session_state["name"] = name
    st.rerun()


def ensure_demo():
    if not any(u["email"] == DEMO_EMAIL for u in load_users()):
        sign_up("Demo Student", DEMO_EMAIL, DEMO_PASSWORD)
    notes = load_notes()
    if not any(n["email"] == DEMO_EMAIL for n in notes):
        notes.append({
            "id": next_id(notes),
            "email": DEMO_EMAIL,
            "subject": "Programming for Problem Solving (C)",
            "unit": "Pointers",
            "name": "Pointer basics",
            "notes": "- A pointer stores the address of a variable.\n- *p gives the value stored at that address.\n- &x gives the address of x.\n- int *p = &x; makes p point to x.",
            "text": "A pointer stores an address. * reads the value at the address. & gives the address.",
            "flowchart": 'digraph G { node [shape=box]; a [label="Declare pointer"]; b [label="Store address with &"]; c [label="Read value with *"]; a -> b -> c; }',
            "questions": [{
                "q": "Which operator gives the value stored at an address?",
                "options": ["&", "*", "->", "."],
                "answer": 1,
                "explanation": "* follows the address and gives the value stored there.",
            }],
            "interval": 1,
            "due": today_str(),
            "last_studied": "",
        })
        save_notes(notes)


def login_screen():
    st.caption("Learn today. Remember tomorrow.")
    tab1, tab2 = st.tabs(["Log in", "Sign up"])

    with tab1:
        email = st.text_input("Email", key="li_email")
        password = st.text_input("Password", type="password", key="li_pw")
        if st.button("Log in"):
            email = email.strip().lower()
            if log_in(email, password):
                start_session(email)
            else:
                st.error("Wrong email or password.")

    with tab2:
        name = st.text_input("Your name", key="su_name")
        email2 = st.text_input("Email", key="su_email")
        password2 = st.text_input("Password (at least 6 characters)", type="password", key="su_pw")
        if st.button("Create account"):
            email2 = email2.strip().lower()
            if not name.strip() or "@" not in email2 or len(password2) < 6:
                st.error("Fill in your name, a valid email, and a password of at least 6 characters.")
            else:
                error = sign_up(name.strip(), email2, password2)
                if error:
                    st.error(error)
                else:
                    start_session(email2)

    st.divider()
    if st.button("Try the demo account"):
        ensure_demo()
        start_session(DEMO_EMAIL)


# =====================================================
# 3. GEMINI (AI): photo to text, short notes, flowchart, test questions
# =====================================================
def get_api_key():
    try:
        return st.secrets["GEMINI_API_KEY"]
    except Exception:
        return os.environ.get("GEMINI_API_KEY", "")


def ask_gemini(contents):
    key = get_api_key()
    if not key:
        raise RuntimeError("No Gemini key found. Add GEMINI_API_KEY to your secrets.")
    client = genai.Client(api_key=key)
    response = client.models.generate_content(model=MODEL_NAME, contents=contents)
    return response.text


def remove_code_fences(text):
    text = text.strip()
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def read_photo(image_bytes, mime_type):
    image = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
    return ask_gemini([image, "Read all the text in this photo of notes. Return only the text, nothing else."])


def make_short_notes(text):
    prompt = ("Write 5 short revision notes from this text. Use bullet points. "
              "Each bullet must be under 15 words.\n\n" + text)
    return ask_gemini([prompt])


def make_flowchart(text):
    prompt = ("Make a flowchart of the main steps in this text, using Graphviz DOT code. "
              "Return only the code, starting with the word digraph.\n\n" + text)
    code = remove_code_fences(ask_gemini([prompt]))
    if not code.startswith("digraph"):
        raise ValueError("Gemini did not return a flowchart. Please try again.")
    return code


def make_questions(text):
    prompt = ("Make 3 multiple-choice questions from this text. Return only a JSON list. "
              "Each item must have these keys: q (the question), options (a list of exactly 4 strings), "
              "answer (the position of the correct option: 0, 1, 2 or 3), "
              "explanation (one sentence explaining the answer).\n\n" + text)
    questions = json.loads(remove_code_fences(ask_gemini([prompt])))
    for item in questions:
        if len(item["options"]) != 4 or item["answer"] not in (0, 1, 2, 3):
            raise ValueError("A question from Gemini was not in the right format. Please try again.")
    return questions


# =====================================================
# 4. SPACED REVISION: the test score sets the next review
# =====================================================
def record_result(note, score, total):
    passed = score / total >= 0.8
    note["interval"] = max(1, note["interval"] * 2) if passed else 1
    note["due"] = str(datetime.date.today() + datetime.timedelta(days=note["interval"]))
    note["last_studied"] = today_str()


# =====================================================
# 5. SHOWING NOTES, FLOWCHART AND TEST
# =====================================================
def show_note(note):
    st.markdown(note["notes"])
    if note.get("flowchart"):
        st.graphviz_chart(note["flowchart"])


def show_test(note, all_notes):
    key = str(note["id"])
    if st.session_state.get("done_" + key):
        st.markdown(st.session_state["result_" + key])
        return

    chosen = []
    for i, q in enumerate(note["questions"]):
        st.markdown(f"**{i + 1}. {q['q']}**")
        answer = st.radio("Answer", q["options"], index=None, key=f"a_{key}_{i}",
                          label_visibility="collapsed")
        chosen.append(answer)

    if st.button("Submit test", key="sub_" + key):
        if any(c is None for c in chosen):
            st.warning("Answer every question first.")
            return
        score = 0
        lines = []
        for i, q in enumerate(note["questions"]):
            right = q["options"][q["answer"]]
            if chosen[i] == right:
                score += 1
                lines.append(f"{i + 1}. Correct. {q['explanation']}")
            else:
                lines.append(f"{i + 1}. Not quite. The right answer is: {right}. {q['explanation']}")
        total = len(note["questions"])
        record_result(note, score, total)
        save_notes(all_notes)
        st.session_state["done_" + key] = True
        st.session_state["result_" + key] = (
            f"**You got {score} out of {total}. Next review: {note['due']}.**\n\n" + "\n\n".join(lines)
        )
        st.rerun()


# =====================================================
# 6. PAGES
# =====================================================
def due_page(mine, all_notes):
    st.header("Due today")
    due = [n for n in mine if n["due"] <= today_str()]
    if not due:
        st.success("Nothing is due right now. Good work.")
    for n in due:
        st.subheader(n["name"])
        st.caption(f"{n['subject']} › {n['unit']} · Review gap: {n['interval']} day(s)")
        with st.expander("Notes and flowchart"):
            show_note(n)
        with st.expander("Test yourself"):
            show_test(n, all_notes)


def add_notes_page(all_notes, email):
    st.header("Add notes")
    subject = st.text_input("Subject", "Programming for Problem Solving (C)")
    unit = st.text_input("Unit", "Pointers")
    name = st.text_input("Topic name", "Pointer basics")
    photo = st.file_uploader("Photo of your notes", type=["jpg", "jpeg", "png"])
    typed = st.text_area("Or paste your notes here")

    if st.button("Create notes, flowchart and test"):
        if not (subject.strip() and unit.strip() and name.strip()):
            st.error("Fill in the subject, unit and topic name.")
            return
        if photo is None and not typed.strip():
            st.error("Upload a photo or paste some text.")
            return
        try:
            with st.spinner("Gemini is working on your notes..."):
                text = typed.strip() if photo is None else read_photo(photo.getvalue(), photo.type)
                text = text[:20000]
                short_notes = make_short_notes(text)
                flow = make_flowchart(text)
                questions = make_questions(text)
        except Exception as e:
            st.error(f"Something went wrong: {e}")
            return

        note = {
            "id": next_id(all_notes),
            "email": email,
            "subject": subject.strip(),
            "unit": unit.strip(),
            "name": name.strip(),
            "notes": short_notes,
            "text": text,
            "flowchart": flow,
            "questions": questions,
            "interval": 1,
            "due": today_str(),
            "last_studied": "",
        }
        all_notes.append(note)
        save_notes(all_notes)
        st.success("Saved. The topic is due today.")
        show_note(note)
        with st.expander("Text Gemini read from your notes"):
            st.write(text)


def my_notes_page(mine):
    st.header("My notes")
    if not mine:
        st.info("No notes yet. Use Add notes to create some.")
        return
    for subject in sorted(set(n["subject"] for n in mine)):
        with st.expander(subject, expanded=True):
            for unit in sorted(set(n["unit"] for n in mine if n["subject"] == subject)):
                st.markdown(f"**{unit}**")
                for n in mine:
                    if n["subject"] == subject and n["unit"] == unit:
                        with st.expander(f"{n['name']} (next review: {n['due']})"):
                            show_note(n)


def app_pages(email, name, all_notes):
    st.sidebar.write(f"Signed in as **{name}**")
    page = st.sidebar.radio("Pages", ["Due today", "Add notes", "My notes"])
    mine = [n for n in all_notes if n["email"] == email]
    st.sidebar.download_button("Download my data", data=json.dumps(mine, indent=2),
                               file_name="recall-backup.json", mime="application/json")
    if st.sidebar.button("Log out"):
        st.session_state.clear()
        st.rerun()

    if page == "Due today":
        due_page(mine, all_notes)
    elif page == "Add notes":
        add_notes_page(all_notes, email)
    else:
        my_notes_page(mine)


# =====================================================
# 7. START THE APP
# =====================================================
st.set_page_config(page_title="RECALL", page_icon="🧠")
st.title("RECALL")

if "email" not in st.session_state:
    login_screen()
else:
    app_pages(st.session_state["email"], st.session_state["name"], load_notes())
