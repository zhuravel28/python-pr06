import sqlite3
from contextlib import closing
from datetime import date
from enum import Enum
from pathlib import Path

import pandas as pd
import streamlit as st
from google import genai
from pydantic import BaseModel, Field

MODEL = "gemini-flash-lite-latest"


class Tonalnist(str, Enum):
    POZYTYVNYI = "позитивний"
    NEITRALNYI = "нейтральний"
    NEHATYVNYI = "негативний"


class Audytoria(str, Enum):
    VSIM = "усім"
    POTSINOVUVACHAM = "поціновувачам"
    NIKOMU = "нікому"
    VAZHKO_SKAZATY = "важко сказати"


class MiyAnaliz(BaseModel):
    pidstava: str = Field(description="Дослівна цитата з відгуку, на якій ґрунтується висновок.")
    tonalnist: Tonalnist
    audytoria: Audytoria | None = Field(
        description="Кому автор радить фільм. Якщо немає підстав для висновку, null."
    )
    temy: list[str] | None = Field(
        min_length=2,
        max_length=4,
        description="Від 2 до 4 тем із відгуку. Якщо визначити дві теми неможливо, null."
    )
    mistyt_spoiler: bool | None = Field(
        description="Чи розкрито сюжетні повороти. Якщо це неможливо визначити з тексту, null."
    )


SYSTEM = (
    "Ти аналітик відгуків про фільми. Працюй українською. "
    "Спирайся тільки на текст відгуку. Якщо значення невідоме й поле "
    "дозволяє null, поверни null. Дослівно копіюй цитату. "
    "Жодних пояснень поза полями схеми."
)


def rozbir(client, text, schema, *, temperature=0.0, usage=None):
    response = client.models.generate_content(
        model=MODEL,
        contents=f"Відгук про фільм:\n{text}",
        config={
            "system_instruction": SYSTEM,
            "response_mime_type": "application/json",
            "response_schema": schema,
            "temperature": temperature,
            "max_output_tokens": 2048,
        },
    )
    if usage is not None:
        usage.append(response.usage_metadata)
    return response.parsed


@st.cache_resource
def klijent():
        return genai.Client(
        api_key=st.secrets["GEMINI_API_KEY"].strip(),
        http_options={"api_version": "v1beta"},
    )


def analiz_vidhuku(text: str) -> MiyAnaliz | None:
    try:
        result = rozbir(klijent(), text, MiyAnaliz)
    except Exception as exc:
        print(
            "PR07: запит не виконано",
            type(exc).__name__,
            getattr(exc, "code", ""),
            getattr(exc, "status", ""),
            flush=True,
        )
        return None

    if result is None:
        print("PR07: немає відповіді за схемою", flush=True)
        return None

    if not result.pidstava.strip() or result.pidstava not in text:
        print("PR07: цитата не збігається з відгуком", flush=True)
        return None

    return result

def pokazaty_analiz_vidhuku():
    with st.form("analiz_vidhuku"):
        text = st.text_area("Ваш відгук про фільм")
        nadislano = st.form_submit_button("Розібрати")

    if not nadislano:
        return
    if not text.strip():
        st.info("Введіть текст відгуку.")
        return

    with st.spinner("Аналізуємо відгук…"):
        result = analiz_vidhuku(text.strip())

    if result is None:
        st.warning("Не вдалося отримати підтверджений розбір. Спробуйте ще раз пізніше.")
        return

    st.metric("Тональність", result.tonalnist.value)
    st.write("Підстава")
    st.text(result.pidstava)
    st.write("Аудиторія —", result.audytoria.value if result.audytoria is not None else "Невідомо")
    st.write("Теми —", ", ".join(result.temy) if result.temy is not None else "Невідомо")
    spoiler = {True: "Так", False: "Ні", None: "Невідомо"}
    st.write("Містить спойлер —", spoiler[result.mistyt_spoiler])


DB = Path(__file__).parent / "kino.db"

ZAPYT = """
SELECT f.id, f.title, f.year, f.director, f.duration_min,
       COUNT(v.id) AS pereglyadiv,
       SUM(v.viewers) AS glyadachiv,
       (SELECT COUNT(*) FROM cast_members AS c WHERE c.film_id = f.id) AS cast_count
FROM films AS f
JOIN views AS v ON v.film_id = f.id
WHERE f.year BETWEEN ? AND ?
  AND v.viewed_on BETWEEN ? AND ?
  AND (? IS NULL OR f.director = ?)
  AND (? = 0 OR f.duration_min >= ?)
GROUP BY f.id
ORDER BY glyadachiv DESC, f.id
"""


@st.cache_data
def chytaty(rik_vid, rik_do, data_vid, data_do, director, tryvalist):
    with closing(sqlite3.connect(DB)) as conn:
        return pd.read_sql_query(
            ZAPYT,
            conn,
            params=(
                rik_vid, rik_do, data_vid, data_do,
                director, director, tryvalist, tryvalist,
            ),
        )


with closing(sqlite3.connect(DB)) as conn:
    films = conn.execute(
        "SELECT id, title, year FROM films ORDER BY title, year, id"
    ).fetchall()
    directors = [
        row[0] for row in conn.execute(
            "SELECT DISTINCT director FROM films ORDER BY director"
        )
    ]
    max_duration = int(conn.execute(
        "SELECT COALESCE(MAX(duration_min), 1) FROM films"
    ).fetchone()[0])

film_labels = {
    film_id: f"{title} ({year})" for film_id, title, year in films
}

st.title("Кінопанель · PY-C2P")

first_date = date(2024, 1, 1)
last_date = date(2025, 12, 31)

with st.sidebar:
    rik_vid, rik_do = st.slider("Роки випуску", 1920, 2020, (1930, 1969))
    dates = st.date_input(
        "Дати переглядів",
        value=(first_date, last_date),
        min_value=first_date,
        max_value=last_date,
    )
    director = st.selectbox(
        "Режисер",
        [None, *directors],
        format_func=lambda name: "Усі режисери" if name is None else name,
    )
    tryvalist = st.slider("Мінімальна тривалість, хв", 0, max_duration, 0)

with st.expander("Додати актора до фільму"):
    with st.form("cast_form"):
        film_id = st.selectbox(
            "Фільм", list(film_labels), format_func=film_labels.get
        )
        actor = st.text_input("Ім’я актора")
        role_name = st.text_input("Назва ролі")
        is_lead = st.checkbox("Головна роль")
        submitted = st.form_submit_button("Зберегти")

    if submitted:
        if not actor.strip() or not role_name.strip():
            st.error("Заповни ім’я актора й назву ролі.")
        else:
            with closing(sqlite3.connect(DB)) as conn:
                conn.execute("PRAGMA foreign_keys = ON")
                with conn:
                    conn.execute(
                        """
                        INSERT INTO cast_members (film_id, actor, role_name, is_lead)
                        VALUES (?, ?, ?, ?)
                        """,
                        (film_id, actor.strip(), role_name.strip(), int(is_lead)),
                    )

            st.session_state["cast_added"] = st.session_state.get("cast_added", 0) + 1
            chytaty.clear()
            st.success("Запис збережено.")

    st.write("Додано за цю сесію:", st.session_state.get("cast_added", 0))

if len(dates) != 2:
    st.info("Обери початкову й кінцеву дати переглядів.")
    st.stop()

df = chytaty(
    rik_vid, rik_do, dates[0].isoformat(), dates[1].isoformat(),
    director, tryvalist,
)

import plotly.express as px

st.metric("Записів акторського складу", int(df["cast_count"].sum()))

tab_data, tab_charts, tab_review = st.tabs(["Дані", "Графіки", "Аналіз відгуку"])

with tab_data:
    if df.empty:
        st.info("За цими фільтрами фільмів не знайдено.")
    else:
        st.dataframe(df.drop(columns="id"), hide_index=True, width="stretch")

with tab_charts:
    if df.empty:
        st.info("За цими фільтрами немає даних для графіків.")
    else:
        left, right = st.columns(2)

        with left:
            st.subheader("Топ-10 фільмів за акторським складом")
            top_cast = df.sort_values(
                ["cast_count", "title"], ascending=[False, True]
            ).head(10).copy()
            top_cast["film_label"] = (
                top_cast["title"] + " (" + top_cast["year"].astype(str) + ")"
            )
            st.bar_chart(
                top_cast,
                x="film_label",
                y="cast_count",
                x_label="Фільм",
                y_label="Записів акторського складу",
                horizontal=True,
            )

        with right:
            st.subheader("Рік випуску та кількість глядачів")
            fig = px.scatter(
                df,
                x="year",
                y="glyadachiv",
                hover_name="title",
                labels={"year": "Рік випуску", "glyadachiv": "Усього глядачів"},
            )
            st.plotly_chart(fig, width="stretch")

with tab_review:
    pokazaty_analiz_vidhuku()
