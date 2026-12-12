import datetime
import json
import os
import re

import streamlit as st
from google import genai
from google.genai import types

DATA_FILE = "data.json"          # where your topics are saved
MODEL_NAME = "gemini-2.5-flash"  # if Gemini says the model is not found, change this to a current model name from Google AI Studio


# ---------- 1. Saving and loading topics ----------
def load_topics():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def save_topics(topics):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(topics, f, indent=2)


def today_str():
    return str(datetime.date.today())


# ---------- 2. Talking to Gemini ----------
def get_api_key():
    # On Streamlit Cloud the key comes from the app settings.
    # On your computer it comes from .streamlit/secrets.toml.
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
    # Gemini sometimes wraps its answer in ``` marks. This removes them.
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


# ---------- 3. Spaced revision: the test result sets the next review ----------
def record_result(topic, score, total):
    passed = score / total >= 0.8          # 80% or more = remembered well
    if passed:
        topic["interval"] = max(1, topic["interval"] * 2)   # gap doubles: 1, 2, 4, 8 days
    else:
        topic["interval"] = 1                                # comes back tomorrow
    due_date = datetime.date.today() + datetime.timedelta(days=topic["interval"])
    topic["due"] = str(due_date)
    topic["last_studied"] = today_str()


# ---------- 4. The test ----------
def show_test(topic, topics):
    base = str(topic["id"])
    if st.session_state.get("done_" + base):
        st.markdown(st.session_state["result_" + base])
        return

    chosen = []
    for i, q in enumerate(topic["questions"]):
        st.markdown(f"**{i + 1}. {q['q']}**")
        answer = st.radio("Your answer", q["options"], index=None,
                          key=f"a_{base}_{i}", label_visibility="collapsed")
        chosen.append(answer)

    if st.button("Submit test", key="submit_" + base):
        if any(c is None for c in chosen):
            st.warning("Please answer every question first.")
            return
        score = 0
        lines = []
        for i, q in enumerate(topic["questions"]):
            correct_text = q["options"][q["answer"]]
            if chosen[i] == correct_text:
                score += 1
                lines.append(f"{i + 1}. Correct. {q['explanation']}")
            else:
                lines.append(f"{i + 1}. Not quite. The right answer is: {correct_text}. {q['explanation']}")
        total = len(topic["questions"])
        record_result(topic, score, total)
        save_topics(topics)
        st.session_state["done_" + base] = True
        st.session_state["result_" + base] = (
            f"**You got {score} out of {total} right. Next review: {topic['due']}.**\n\n"
            + "\n\n".join(lines)
        )
        st.rerun()


# ---------- 5. Pages ----------
def page_due(topics):
    st.header("Due today")
    due = [t for t in topics if t["due"] <= today_str()]
    if not due:
        st.success("Nothing is due right now.")
    else:
        st.info(f"{len(due)} topic(s) due. Read the notes, then take the test.")

    for t in due:
        st.subheader(t["name"])
        st.caption(f"{t['subject']} › {t['unit']} · Review gap: {t['interval']} day(s)")
        with st.expander("Read notes"):
            st.markdown(t["notes"])
            if t.get("flowchart"):
                st.graphviz_chart(t["flowchart"])
        with st.expander("Start test"):
            show_test(t, topics)


def page_upload(topics):
    st.header("Add notes")
    subject = st.text_input("Subject", "Programming for Problem Solving (C)")
    unit = st.text_input("Unit", "Pointers")
    name = st.text_input("Topic name", "Pointer basics")
    photo = st.file_uploader("Photo of your notes (JPG or PNG)", type=["jpg", "jpeg", "png"])
    typed = st.text_area("Or type or paste your notes here")

    if st.button("Create revision material"):
        if not (subject.strip() and unit.strip() and name.strip()):
            st.error("Fill in the subject, unit and topic name.")
            return
        if photo is None and not typed.strip():
            st.error("Upload a photo or type your notes.")
            return
        try:
            with st.spinner("Gemini is reading your notes..."):
                text = typed.strip()
                if photo is not None:
                    text = read_photo(photo.getvalue(), photo.type)
                notes = make_short_notes(text)
                flowchart = make_flowchart(text)
                questions = make_questions(text)
        except Exception as e:
            st.error(f"Something went wrong: {e}")
            return

        new_id = max([t["id"] for t in topics], default=0) + 1
        topics.append({
            "id": new_id,
            "subject": subject.strip(),
            "unit": unit.strip(),
            "name": name.strip(),
            "notes": notes,
            "text": text,
            "flowchart": flowchart,
            "questions": questions,
            "interval": 1,
            "due": today_str(),
            "last_studied": None,
        })
        save_topics(topics)
        st.success("Saved. The topic is due today.")
        st.markdown(notes)
        st.graphviz_chart(flowchart)
        with st.expander("Text Gemini read from your notes"):
            st.write(text)


def page_library(topics):
    st.header("Library")
    if not topics:
        st.info("No topics yet. Add some on the Upload notes page.")
        return
    for subject in sorted(set(t["subject"] for t in topics)):
        with st.expander(subject, expanded=True):
            for unit in sorted(set(t["unit"] for t in topics if t["subject"] == subject)):
                st.markdown(f"**{unit}**")
                for t in topics:
                    if t["subject"] == subject and t["unit"] == unit:
                        st.write(f"- {t['name']} (next review: {t['due']})")


# ---------- 6. Start the app ----------
st.set_page_config(page_title="RECALL", page_icon="🧠")
st.title("RECALL")
st.caption("Learn today. Remember tomorrow.")

topics = load_topics()
page = st.sidebar.radio("Pages", ["Due today", "Upload notes", "Library"])

if page == "Due today":
    page_due(topics)
elif page == "Upload notes":
    page_upload(topics)
else:
    page_library(topics)
