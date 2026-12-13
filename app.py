import datetime
import hashlib
import html
import json
import os
import re

import pandas as pd
import streamlit as st
from google import genai
from google.genai import types

# ---------- Settings ----------
st.set_page_config(page_title="RECALL", page_icon="🧠", layout="wide")

MODEL_NAME = "gemini-3.5-flash-lite"   # if Gemini says the model is not found, change this to a current model name
LOCAL_FILE = "data.json"               # where topics are saved
DEMO_EMAIL = "demo@recall.app"
DEMO_PASSWORD = "demo1234"
PASS_MARK = 80                         # score (in %) needed to count as "remembered well"
MINUTES_PER_TOPIC = 5                  # used for the "today's plan" time estimate

NOTE_HEADERS = ["id", "email", "subject", "unit", "name", "notes", "text", "flowchart",
                "interval", "due", "last_studied", "last_score", "history_json", "questions_json"]
USER_HEADERS = ["email", "name", "salt", "pw_hash"]

# Purple and black colours from the presentation
SUBJECT_COLOURS = ["#7c5cff", "#c2410c", "#0f766e", "#be185d", "#1d4ed8", "#a16207"]
st.markdown("""
<style>
.stApp { background: linear-gradient(180deg, #0d0a1a 0%, #161129 100%); color: #f1ecff; }
[data-testid="stSidebar"] { background: #100c20; }
h1, h2, h3 { color: #c4b0ff !important; }
p, label, li, [data-testid="stCaptionContainer"] { color: #e6dfff; }
.stButton button, [data-testid="stButton"] button {
    background-color: #7c5cff; color: #ffffff; border: 0; border-radius: 10px; font-weight: 600;
}
.stButton button:hover { background-color: #8f75ff; color: #ffffff; }
[data-testid="stMetric"] { background: #1d1733; border: 1px solid #3a2d66; border-radius: 14px; padding: 12px; }
[data-testid="stMetricValue"] { color: #c4b0ff; }
[data-testid="stExpander"] { background: #1a1430; border: 1px solid #3a2d66; border-radius: 12px; }
[data-testid="stTextInput"] input, [data-testid="stTextArea"] textarea { background: #1d1733; color: #f1ecff; }
.welcome { background: linear-gradient(135deg, #7c5cff, #2a1d5c); border-radius: 16px;
           padding: 18px 20px; color: #ffffff; margin-bottom: 12px; }
.welcome .hello { font-size: 1.4rem; font-weight: 700; }
.step { background: #1d1733; border: 1px solid #3a2d66; border-radius: 14px; padding: 12px;
        min-height: 120px; color: #e6dfff; }
.step-num { display: inline-block; background: #7c5cff; color: #ffffff; border-radius: 50%;
            width: 26px; height: 26px; text-align: center; line-height: 26px; font-weight: 700; margin-bottom: 6px; }
.badge { display: inline-block; background: #2a1d5c; border: 1px solid #7c5cff; color: #e6dfff;
         border-radius: 999px; padding: 3px 10px; margin: 2px 4px 2px 0; font-size: 0.9rem; }
.tag { display: inline-block; color: #ffffff; border-radius: 6px; padding: 1px 8px;
       font-size: 0.85rem; font-weight: 600; }
</style>
""", unsafe_allow_html=True)


# =====================================================
# 1. STORAGE (a local file for now)
# =====================================================
def read_local():
    if os.path.exists(LOCAL_FILE):
        with open(LOCAL_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def read_table(name):
    return read_local().get(name, [])


def write_table(name, rows):
    data = read_local()
    data[name] = rows
    with open(LOCAL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_users():
    return read_table("users")


def save_users(users):
    write_table("users", users)


def load_notes():
    notes = []
    for r in read_table("notes"):
        if not r.get("email"):
            continue
        # Older versions saved questions and history as text (questions_json, history_json).
        # This reads both the old and the new layout, so existing data still works.
        questions = r["questions"] if "questions" in r else json.loads(r.get("questions_json") or "[]")
        history = r["history"] if "history" in r else json.loads(r.get("history_json") or "[]")
        last_score = r.get("last_score")
        notes.append({
            "id": int(r["id"]),
            "email": r["email"],
            "subject": r["subject"],
            "unit": r["unit"],
            "name": r["name"],
            "notes": r["notes"],
            "text": r["text"],
            "flowchart": r["flowchart"],
            "questions": questions,
            "interval": int(r["interval"] or 1),
            "due": r["due"],
            "last_studied": r.get("last_studied") or "",
            "last_score": None if last_score in (None, "") else int(last_score),
            "history": history,
        })
    return notes


def save_notes(notes):
    write_table("notes", notes)


def next_id(notes):
    return max([n["id"] for n in notes], default=0) + 1


def today_str():
    return str(datetime.date.today())


# =====================================================
# 2. ACCOUNTS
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
            "questions": [
                {"q": "Which operator gives the value stored at an address?",
                 "options": ["&", "*", "->", "."], "answer": 1,
                 "explanation": "* follows the address and gives the value stored there."},
                {"q": "Which operator gives the address of a variable?",
                 "options": ["&", "*", "->", "."], "answer": 0,
                 "explanation": "& gives the address of the variable."},
                {"q": "What does int *p = &x; do?",
                 "options": ["Copies x into p", "Makes p point to x", "Deletes x", "Doubles x"], "answer": 1,
                 "explanation": "p now stores the address of x."},
            ],
            "interval": 1,
            "due": today_str(),
            "last_studied": "",
            "last_score": None,
            "history": [],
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
# 3. GEMINI (AI)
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


def upload_mime(upload):
    # Some browsers send an empty file type for PDFs, so check the file name instead
    name = upload.name.lower()
    if name.endswith(".pdf"):
        return "application/pdf"
    if name.endswith(".png"):
        return "image/png"
    return "image/jpeg"


def read_file(file_bytes, mime_type):
    # Works for photos (image/jpeg, image/png) and PDFs (application/pdf)
    part = types.Part.from_bytes(data=file_bytes, mime_type=mime_type)
    return ask_gemini([part, "Read all the text in these notes. Return only the text, nothing else."])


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
    prompt = ("Make exactly 10 multiple-choice questions from this text. Mix easy and harder questions. "
              "Return only a JSON list. Each item must have these keys: q (the question), "
              "options (a list of exactly 4 strings), answer (the position of the correct option: 0, 1, 2 or 3), "
              "explanation (one sentence explaining the answer).\n\n" + text)
    questions = json.loads(remove_code_fences(ask_gemini([prompt])))
    if len(questions) < 5:
        raise ValueError("Gemini made too few questions. Please try again.")
    for item in questions:
        if len(item["options"]) != 4 or item["answer"] not in (0, 1, 2, 3):
            raise ValueError("A question from Gemini was not in the right format. Please try again.")
    return questions


def explain_simply(text):
    prompt = ("Explain these notes in simple words for a first-year college student. "
              "Use short sentences, plain words, and one small everyday example. "
              "Use bullet points.\n\nNotes:\n" + text[:20000])
    return ask_gemini([prompt])


def answer_from_notes(text, question):
    prompt = ("Answer the question using only the notes below. "
              "If the notes do not contain the answer, reply exactly: This is not in your notes. "
              "Keep the answer short and clear.\n\nNotes:\n" + text[:20000] + "\n\nQuestion: " + question)
    return ask_gemini([prompt])


# =====================================================
# 4. SPACED REVISION AND STATUS
# =====================================================
def record_result(note, score, total):
    percent = round(score / total * 100)
    passed = percent >= PASS_MARK
    note["interval"] = max(1, note["interval"] * 2) if passed else 1
    note["due"] = str(datetime.date.today() + datetime.timedelta(days=note["interval"]))
    note["last_studied"] = today_str()
    note["last_score"] = percent
    note["history"].append({"date": today_str(), "score": percent})


def status_tags(note):
    tags = []
    if note["due"] <= today_str():
        tags.append("🔴 Due")
    if note["last_score"] is None:
        tags.append("🆕 New")
    elif note["last_score"] < PASS_MARK:
        tags.append("🟠 Weak")
    else:
        tags.append("🟢 Strong")
    return " · ".join(tags)


def streak_days(mine):
    dates = set()
    for n in mine:
        for h in n["history"]:
            dates.add(h["date"])
    day = datetime.date.today()
    if str(day) not in dates:
        day -= datetime.timedelta(days=1)   # the streak still counts if you studied yesterday
    count = 0
    while str(day) in dates:
        count += 1
        day -= datetime.timedelta(days=1)
    return count


def average_score(mine):
    scored = [n["last_score"] for n in mine if n["last_score"] is not None]
    return round(sum(scored) / len(scored)) if scored else 0


def subject_tag(subject):
    colour = SUBJECT_COLOURS[sum(ord(c) for c in subject) % len(SUBJECT_COLOURS)]
    return f'<span class="tag" style="background:{colour}">{html.escape(subject)}</span>'


def badges(mine):
    earned = []
    all_scores = [h["score"] for n in mine for h in n["history"]]
    if all_scores:
        earned.append("🎯 First test")
    if streak_days(mine) >= 3:
        earned.append("🔥 3-day streak")
    if 100 in all_scores:
        earned.append("⭐ Perfect score")
    if any(len(n["history"]) >= 2 and n["history"][0]["score"] < PASS_MARK
           and n["last_score"] is not None and n["last_score"] >= PASS_MARK for n in mine):
        earned.append("💪 Weak topic beaten")
    if len(mine) >= 5:
        earned.append("📚 5 topics added")
    return earned


def badge_row(mine):
    earned = badges(mine)
    if earned:
        spans = "".join(f'<span class="badge">{b}</span>' for b in earned)
        st.markdown("**Your badges:** " + spans, unsafe_allow_html=True)
    else:
        st.caption("No badges yet. Take your first test to earn one!")


def welcome_banner(name, mine):
    today = today_str()
    todo = [n for n in mine if n["due"] <= today or n["last_studied"] == today]
    done = [n for n in todo if n["last_studied"] == today]
    if not todo:
        msg = "No topics to revise today. Add notes to start a new topic."
    elif len(done) == len(todo):
        msg = "Today's plan is done. Well done!"
    else:
        left = len(todo) - len(done)
        msg = f"{left} topic(s) left for today, about {left * MINUTES_PER_TOPIC} minutes."
    st.markdown(f'<div class="welcome"><div>{msg}</div></div>', unsafe_allow_html=True)
    if todo:
        st.progress(len(done) / len(todo), text=f"Today's plan: {len(done)} of {len(todo)} done")


# =====================================================
# 5. SHARED PARTS: notes, flowchart, test, flashcards, explain
# =====================================================
def show_note(note):
    st.markdown(note["notes"])
    if note.get("flowchart"):
        st.graphviz_chart(note["flowchart"])


def show_test(note, all_notes):
    key = str(note["id"])
    score = 0
    all_answered = True

    for i, q in enumerate(note["questions"]):
        st.markdown(f"**{i + 1}. {q['q']}**")
        choice = st.radio("Answer", q["options"], index=None,
                          key=f"a_{key}_{i}", label_visibility="collapsed")
        if choice is None:
            all_answered = False
            continue
        right = q["options"][q["answer"]]
        if choice == right:
            score += 1
            st.success(f"Correct. {q['explanation']}")
        else:
            st.error(f"Not quite. The right answer is: {right}. {q['explanation']}")

    total = len(note["questions"])
    if not all_answered:
        st.info(f"Answer all {total} questions to see your score.")
        return

    counted_now = False
    if note["last_studied"] != today_str():
        record_result(note, score, total)
        save_notes(all_notes)
        counted_now = True

    percent = round(score / total * 100)
    st.markdown(f"**You scored {percent}% ({score} out of {total}). Next review: {note['due']}.**")
    if not counted_now:
        st.caption("Only your first test each day changes the review date.")


def flashcards(note):
    key = f"fc_{note['id']}"
    qs = note["questions"]
    idx = st.session_state.get(key + "_i", 0) % len(qs)
    show_answer = st.session_state.get(key + "_show", False)
    q = qs[idx]

    st.caption(f"Card {idx + 1} of {len(qs)}")
    st.markdown(f"### {q['q']}")
    if show_answer:
        st.success(f"{q['options'][q['answer']]}. {q['explanation']}")
    col1, col2 = st.columns(2)
    if col1.button("Show answer", key=key + "_flip"):
        st.session_state[key + "_show"] = True
        st.rerun()
    if col2.button("Next card", key=key + "_next"):
        st.session_state[key + "_i"] = (idx + 1) % len(qs)
        st.session_state[key + "_show"] = False
        st.rerun()


def explain_button(note):
    key = f"ex_{note['id']}"
    if st.button("Explain it simply", key="btn_" + key):
        with st.spinner("Writing a simple explanation..."):
            try:
                st.session_state[key] = explain_simply(note["text"])
            except Exception as e:
                st.session_state[key] = f"Could not explain right now: {e}"
    if key in st.session_state:
        st.markdown(st.session_state[key])


# =====================================================
# 6. PAGES
# =====================================================
def stats_row(mine):
    today = today_str()
    due_count = sum(1 for n in mine if n["due"] <= today)
    learned = sum(1 for n in mine if n["last_score"] is not None)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Due today", due_count)
    c2.metric("Topics learned", learned)
    c3.metric("Average score", f"{average_score(mine)}%")
    c4.metric("Study streak", f"{streak_days(mine)} day(s)")


def todays_plan(mine):
    today = today_str()
    pending = [n for n in mine if n["due"] <= today and n["last_studied"] != today]
    if pending:
        st.info(f"Today's plan: {len(pending)} topic(s) to revise, about "
                f"{len(pending) * MINUTES_PER_TOPIC} minutes.")
    else:
        st.success("Today's plan is done. Well done!")


def home_page(name, mine, all_notes):
    st.header("Home")
    welcome_banner(name, mine)
    stats_row(mine)
    badge_row(mine)
    st.divider()

    today = today_str()
    # Topics due today, plus topics you already did today so they don't vanish while you work
    due = [n for n in mine if n["due"] <= today or n["last_studied"] == today]
    if not due:
        st.caption("No topics right now. Add notes to start.")
    for n in due:
        st.subheader(n["name"])
        st.markdown(subject_tag(n["subject"]) + f" &nbsp; {html.escape(n['unit'])} · {status_tags(n)}",
                    unsafe_allow_html=True)
        with st.expander("Notes and flowchart"):
            show_note(n)
            explain_button(n)
        with st.expander("Test yourself (10 questions)"):
            show_test(n, all_notes)
        with st.expander("Flashcards"):
            flashcards(n)
        if st.button("Delete this topic", key=f"home_del_{n['id']}"):
            all_notes[:] = [x for x in all_notes if x["id"] != n["id"]]
            save_notes(all_notes)
            st.rerun()


def add_notes_page(all_notes, email):
    st.header("Add notes")
    subject = st.text_input("Subject", "Programming for Problem Solving (C)")
    unit = st.text_input("Unit", "Pointers")
    name = st.text_input("Topic name", "Pointer basics")
    upload = st.file_uploader("Photo or PDF of your notes", type=["jpg", "jpeg", "png", "pdf"])
    typed = st.text_area("Or paste your notes or describe the topic here")

    if st.button("Create notes, flowchart and test"):
        if not (subject.strip() and unit.strip() and name.strip()):
            st.error("Fill in the subject, unit and topic name.")
            return
        if upload is None and not typed.strip():
            st.error("Upload a photo or PDF, or type some text.")
            return
        if any(n["email"] == email and n["subject"] == subject.strip() and n["unit"] == unit.strip()
               and n["name"] == name.strip() for n in all_notes):
            st.error("You already have a topic with this subject, unit and topic name. "
                     "Change the topic name, or delete the old one from Home or Library.")
            return
        try:
            with st.spinner("Gemini is working on your notes... a PDF can take about a minute."):
                text = typed.strip() if upload is None else read_file(upload.getvalue(), upload_mime(upload))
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
            "last_score": None,
            "history": [],
        }
        all_notes.append(note)
        save_notes(all_notes)
        st.success("Saved. The topic is due today.")
        show_note(note)
        with st.expander("Text Gemini read from your notes"):
            st.write(text)


def progress_charts(mine):
    st.subheader("Your progress")
    rows = {}
    for n in mine:
        for h in n["history"]:
            rows.setdefault(h["date"], []).append(h["score"])
    if not rows:
        st.info("Your progress chart appears after your first test.")
        return
    # Shown as a table with progress bars: it always displays every test clearly,
    # even when there is only one test, and has no zoom or hover glitches.
    overall = pd.DataFrame({
        "Date": list(sorted(rows.keys())),
        "Average score": [round(sum(v) / len(v)) for d, v in sorted(rows.items())],
    })
    st.caption("Average score on each day you tested")
    st.dataframe(
        overall, hide_index=True,
        column_config={"Average score": st.column_config.ProgressColumn(
            "Average score", min_value=0, max_value=100, format="%d%%")},
    )

    with_history = {f"{n['name']} ({n['subject']})": n for n in mine if n["history"]}
    if with_history:
        pick = st.selectbox("Score history for one topic", list(with_history.keys()))
        topic_df = pd.DataFrame(with_history[pick]["history"])[["date", "score"]]
        topic_df.columns = ["Date", "Score"]
        st.dataframe(
            topic_df, hide_index=True,
            column_config={"Score": st.column_config.ProgressColumn(
                "Score", min_value=0, max_value=100, format="%d%%")},
        )


def library_page(mine, all_notes):
    st.header("Library")
    progress_charts(mine)
    st.divider()

    search = st.text_input("Search topics", placeholder="Type a subject, unit or topic")
    choice = st.selectbox("Show", ["All", "Due", "Weak", "Strong", "New"])
    today = today_str()

    def keep(n):
        text = (n["subject"] + " " + n["unit"] + " " + n["name"]).lower()
        if search and search.lower() not in text:
            return False
        if choice == "Due":
            return n["due"] <= today
        if choice == "Weak":
            return n["last_score"] is not None and n["last_score"] < PASS_MARK
        if choice == "Strong":
            return n["last_score"] is not None and n["last_score"] >= PASS_MARK
        if choice == "New":
            return n["last_score"] is None
        return True

    shown = [n for n in mine if keep(n)]
    if not shown:
        st.info("No topics match. Try another filter or search.")
        return

    for subject in sorted(set(n["subject"] for n in shown)):
        st.markdown(subject_tag(subject), unsafe_allow_html=True)
        for unit in sorted(set(n["unit"] for n in shown if n["subject"] == subject)):
            st.markdown(f"**{unit}**")
            for n in shown:
                if n["subject"] == subject and n["unit"] == unit:
                    with st.expander(f"{n['name']}   {status_tags(n)}"):
                        scores = ", ".join(f"{h['score']}% ({h['date']})" for h in n["history"]) or "none yet"
                        st.caption(f"Last studied: {n['last_studied'] or 'never'} · "
                                   f"Next review: {n['due']} · Scores: {scores}")
                        show_note(n)
                        explain_button(n)
                        if st.button("Delete this topic", key=f"del_{n['id']}"):
                            all_notes[:] = [x for x in all_notes if x["id"] != n["id"]]
                            save_notes(all_notes)
                            st.rerun()


def ask_page(mine):
    st.header("Ask my notes")
    if not mine:
        st.info("Add some notes first, then ask questions about them here.")
        return
    topics = {f"{n['subject']} › {n['unit']} › {n['name']}": n for n in mine}
    label = st.selectbox("Choose a topic", list(topics.keys()))
    st.caption("Try an example question:")
    examples = ["What is the main idea?", "What are the key terms?", "What should I remember for the test?"]
    for i, (col, ex) in enumerate(zip(st.columns(3), examples)):
        if col.button(ex, key=f"ex_q_{i}"):
            st.session_state["ask_q"] = ex
    question = st.text_input("Your question", key="ask_q", placeholder="For example: What does & do?")
    if st.button("Ask"):
        if not question.strip():
            st.error("Type a question first.")
        else:
            with st.spinner("Reading your notes..."):
                try:
                    st.markdown(answer_from_notes(topics[label]["text"], question.strip()))
                except Exception as e:
                    st.error(f"Could not answer right now: {e}")


def app_pages(email, name, all_notes):
    st.sidebar.write(f"Signed in as **{name}**")
    page = st.sidebar.radio("Pages", ["Home", "Add notes", "Library", "Ask my notes"])
    mine = [n for n in all_notes if n["email"] == email]
    st.sidebar.download_button("Download my data", data=json.dumps(mine, indent=2),
                               file_name="recall-backup.json", mime="application/json")
    if st.sidebar.button("Log out"):
        st.session_state.clear()
        st.rerun()
    with st.sidebar.expander("Delete all my topics"):
        st.caption("This removes every topic on your account. It cannot be undone.")
        if st.button("Yes, delete all my topics", key="clear_all"):
            all_notes[:] = [n for n in all_notes if n["email"] != email]
            save_notes(all_notes)
            st.rerun()

    if page == "Home":
        home_page(name, mine, all_notes)
    elif page == "Add notes":
        add_notes_page(all_notes, email)
    elif page == "Library":
        library_page(mine, all_notes)
    else:
        ask_page(mine)


# =====================================================
# 7. START THE APP
# =====================================================
st.title("RECALL")

if "email" not in st.session_state:
    login_screen()
else:
    app_pages(st.session_state["email"], st.session_state["name"], load_notes())
