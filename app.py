# app.py
import os
import json
import random
from flask import Flask, render_template, request, redirect, url_for, flash
from flask_login import (
    LoginManager,
    login_user,
    logout_user,
    login_required,
    current_user,
)
from werkzeug.security import generate_password_hash, check_password_hash
from openai import OpenAI

from questions import QUESTIONS
from db import db, User, InterviewRecord

app = Flask(__name__)
app.config["SECRET_KEY"] = "change-this-secret-key" 
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///interview.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login" 
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

def filter_questions(category: str, level: int, count: int):
    """카테고리/난이도 조건에 맞는 질문 랜덤 추출"""
    filtered = []

    for q in QUESTIONS:
        category_ok = (category == "전체") or (q["category"] == category)
        level_ok = q["level"] <= level

        if category_ok and level_ok:
            filtered.append(q)

    if not filtered:
        return []

    if count > len(filtered):
        count = len(filtered)

    return random.sample(filtered, count)


def ai_feedback(question: str, answer: str) -> dict:
    """
    ChatGPT에게 답변 평가 요청
    반환 형식: {"score": int(0~100), "feedback": str}
    """
    answer = (answer or "").strip()
    if not answer:
        return {"score": 0, "feedback": "❗ 답변이 비어 있습니다. 최소 3~5문장 이상 작성해 주세요."}

    prompt = f"""
당신은 실제 기업의 인사팀 면접관입니다.
지원자의 답변을 아래 기준으로 평가하세요.

[평가 기준]
1) 논리 구조 (상황→행동→결과)
2) 구체성 (사례, 수치, 행동)
3) 직무 적합성
4) 소통 능력
5) 전반적인 완성도

다음 형식의 JSON으로만 답변하세요 (설명 없이 JSON만 출력):

{{
  "score": 숫자,   // 0~100 사이의 정수 점수
  "feedback": "여기에 한국어로 피드백 내용을 여러 줄로 작성"
}}

[면접 질문]
{question}

[지원자 답변]
{answer}
"""

    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=500,
            temperature=0.3,
        )
        raw = response.choices[0].message.content.strip()

        data = json.loads(raw)

        score = int(data.get("score", 0))
        feedback = str(data.get("feedback", "")).strip()

        if score < 0:
            score = 0
        if score > 100:
            score = 100
        if not feedback:
            feedback = "⚠ AI가 피드백을 생성하지 못했습니다. 다시 시도해 주세요."

        return {"score": score, "feedback": feedback}

    except Exception as e:
        return {
            "score": 0,
            "feedback": f"⚠ AI 피드백 생성 중 오류가 발생했습니다: {e}",
        }

def get_category_by_question_text(question_text: str) -> str:
    """
    저장된 question 텍스트를 보고 해당 질문의 category를 찾아오는 헬퍼 함수.
    일치하는 것이 없으면 '기타' 반환.
    """
    q_text = (question_text or "").strip()
    for q in QUESTIONS:
        if q.get("text") == q_text:
            return q.get("category", "기타")
    return "기타"

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        nickname = (request.form.get("nickname") or "").strip()
        pw = request.form.get("password") or ""
        pw2 = request.form.get("password2") or ""

        if not email or not nickname or not pw:
            flash("모든 필드를 입력해 주세요.", "error")
            return redirect(url_for("signup"))

        if pw != pw2:
            flash("비밀번호가 서로 일치하지 않습니다.", "error")
            return redirect(url_for("signup"))

        existing = User.query.filter_by(email=email).first()
        if existing:
            flash("이미 가입된 이메일입니다. 로그인해 주세요.", "error")
            return redirect(url_for("login"))

        hashed = generate_password_hash(pw)
        user = User(email=email, pw_hash=hashed, nickname=nickname)
        db.session.add(user)
        db.session.commit()

        flash("회원가입이 완료되었습니다. 로그인해 주세요.", "success")
        return redirect(url_for("login"))

    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""

        user = User.query.filter_by(email=email).first()

        if not user or not check_password_hash(user.pw_hash, pw):
            flash("이메일 또는 비밀번호가 올바르지 않습니다.", "error")
            return redirect(url_for("login"))

        login_user(user)
        flash("로그인 성공!", "success")
        return redirect(url_for("index"))

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("로그아웃 되었습니다.", "success")
    return redirect(url_for("login"))

@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    generated_questions = []
    error_message = None

    selected_category = "전체"
    selected_level = "2"
    selected_count = "3"

    if request.method == "POST":
        selected_category = request.form.get("category", "전체")
        selected_level = request.form.get("level", "2")
        selected_count = request.form.get("count", "3")

        try:
            level = int(selected_level)
            count = int(selected_count)

            generated_questions = filter_questions(selected_category, level, count)

            if not generated_questions:
                error_message = "조건에 맞는 질문이 없습니다. 질문 데이터나 조건을 다시 확인해 주세요."

        except ValueError:
            error_message = "난이도는 1~3, 개수는 1 이상의 숫자로 입력해 주세요."

    return render_template(
        "index.html",
        questions=generated_questions,
        error_message=error_message,
        selected_category=selected_category,
        selected_level=selected_level,
        selected_count=selected_count,
    )


@app.route("/feedback", methods=["POST"])
@login_required
def feedback():
    """
    질문/답변들을 받아서 AI 피드백까지 생성하고 DB에 저장
    """
    results = []
    total = int(request.form.get("total", 0))

    for i in range(total):
        q_text = (request.form.get(f"question_{i}", "") or "").strip()
        a_text = (request.form.get(f"answer_{i}", "") or "").strip()

        if not q_text:
            continue

        fb_data = ai_feedback(q_text, a_text)
        fb_text = fb_data["feedback"]
        score = fb_data["score"]

        record = InterviewRecord(
            user_id=current_user.id,
            question=q_text,
            answer=a_text,
            feedback=fb_text,
            score=score,
        )
        db.session.add(record)
        db.session.commit()

        results.append(
            {
                "question": q_text,
                "answer": a_text,
                "feedback": fb_text,
                "score": score,
            }
        )


    return render_template("feedback.html", results=results)

@app.route("/dashboard")
@login_required
def dashboard():
    """
    점수 추이 / 카테고리별 평균 / 답변 길이 vs 점수 차트를 보여주는 대시보드
    """
    records = (
        InterviewRecord.query.filter_by(user_id=current_user.id)
        .order_by(InterviewRecord.created_at.asc())
        .all()
    )

    labels = []  
    scores = [] 

    cat_score_sum = {}
    cat_score_count = {}

    lengths = [] 
    length_scores = []  

    for r in records:
        if r.score is None:
            continue

        labels.append(r.created_at.strftime("%Y-%m-%d"))
        scores.append(r.score)

        cat = get_category_by_question_text(r.question)
        cat_score_sum[cat] = cat_score_sum.get(cat, 0) + r.score
        cat_score_count[cat] = cat_score_count.get(cat, 0) + 1

        ans_text = (r.answer or "").strip()
        length = len(ans_text)
        lengths.append(length)
        length_scores.append(r.score)

    cat_labels = []
    cat_avgs = []
    for cat, total in cat_score_sum.items():
        cnt = cat_score_count.get(cat, 1)
        cat_labels.append(cat)
        cat_avgs.append(round(total / cnt, 1))

    return render_template(
        "dashboard.html",
        labels=labels,
        scores=scores,
        cat_labels=cat_labels,
        cat_avgs=cat_avgs,
        lengths=lengths,
        length_scores=length_scores,
    )

@app.route("/weak-history")
@login_required
def weak_history():
    """
    점수가 낮았던(예: 60점 이하) 질문만 모아서
    같은 질문에 대해 '첫 답변 vs 최신 답변'을 비교해 보여주는 오답노트 페이지
    """
    THRESHOLD = 60  

    records = (
        InterviewRecord.query.filter(
            InterviewRecord.user_id == current_user.id,
            InterviewRecord.score != None,
            InterviewRecord.score <= THRESHOLD,
        )
        .order_by(InterviewRecord.created_at.asc())
        .all()
    )

    grouped = {} 

    for r in records:
        q = (r.question or "").strip()
        if not q:
            continue

        if q not in grouped:
            grouped[q] = {
                "question": q,
                "first": r,
                "latest": r,
                "count": 1,
            }
        else:
            grouped[q]["count"] += 1

            if r.created_at < grouped[q]["first"].created_at:
                grouped[q]["first"] = r
            if r.created_at > grouped[q]["latest"].created_at:
                grouped[q]["latest"] = r

    items = list(grouped.values())
    items.sort(key=lambda x: x["latest"].created_at, reverse=True)

    return render_template(
        "weak_history.html",
        items=items,
        threshold=THRESHOLD,
    )

@app.route("/history")
@login_required
def history():
    records = (
        InterviewRecord.query.filter_by(user_id=current_user.id)
        .order_by(InterviewRecord.created_at.desc())
        .all()
    )
    return render_template("history.html", records=records)

if __name__ == "__main__":
    with app.app_context():
        db.create_all()  
    app.run(debug=True)
