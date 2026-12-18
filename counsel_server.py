import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


BASE = os.path.dirname(os.path.abspath(__file__))
PROFILE_DIR = os.path.join(BASE, "profiles")
HISTORY_DIR = os.path.join(BASE, "histories")
LEGACY_PROFILE = os.path.join(BASE, "student_profile.json")
LEGACY_HISTORY = os.path.join(BASE, "counsel_history.json")
HTML_FILE = os.path.join(BASE, "counsel_bot.html")
OLLAMA_URL = "http://localhost:11434/api/chat"
os.makedirs(PROFILE_DIR, exist_ok=True)
os.makedirs(HISTORY_DIR, exist_ok=True)
history_lock = threading.Lock()


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


def student_path(student_id, directory):
    student_id = student_id.strip()
    if not student_id:
        raise ValueError("학번이 필요합니다.")
    safe_id = urllib.parse.quote(student_id, safe="")
    return os.path.join(directory, safe_id + ".json")


def migrate_legacy_data():
    legacy_profile = read_json(LEGACY_PROFILE)
    if not isinstance(legacy_profile, dict):
        return
    student_id = str(legacy_profile.get("studentId", "")).strip()
    if not student_id:
        return
    profile_path = student_path(student_id, PROFILE_DIR)
    personal_profile = read_json(profile_path)
    personal_has_data = isinstance(personal_profile, dict) and any(
        str(personal_profile.get(key, "")).strip()
        for key in ("name", "major", "strength", "activities", "concern")
    )
    legacy_has_data = any(
        str(legacy_profile.get(key, "")).strip()
        for key in ("name", "major", "strength", "activities", "concern")
    )
    if not personal_has_data and legacy_has_data:
        write_json(profile_path, legacy_profile)

    history_path = student_path(student_id, HISTORY_DIR)
    if not os.path.exists(history_path):
        legacy_history = read_json(LEGACY_HISTORY)
        write_json(history_path, legacy_history if isinstance(legacy_history, list) else [])


migrate_legacy_data()


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise ValueError("JSON 본문이 필요합니다.")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def student_id(self):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        values = query.get("studentId", [])
        return values[0].strip() if values else ""

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/":
            try:
                with open(HTML_FILE, "rb") as file:
                    body = file.read()
            except FileNotFoundError:
                self.send_error(404, "counsel_bot.html not found")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/lookup":
            student_id = self.student_id()
            if not student_id:
                self.send_json(400, {"error": "학번을 입력하세요."})
                return
            try:
                profile_path = student_path(student_id, PROFILE_DIR)
                history_path = student_path(student_id, HISTORY_DIR)
                profile = read_json(profile_path)
                history_file_exists = os.path.exists(history_path)
                history = read_json(history_path)
                if not history_file_exists:
                    write_json(history_path, [])
                profile_exists = isinstance(profile, dict)
                if not isinstance(history, list):
                    history = []
                self.send_json(200, {
                    "studentId": student_id,
                    "profileExists": profile_exists,
                    "profile": profile if profile_exists else {},
                    "historyExists": history_file_exists,
                    "historyCount": len(history),
                    "history": history,
                })
            except (OSError, json.JSONDecodeError, ValueError) as error:
                self.send_json(500, {"error": str(error)})
            return

        if parsed.path == "/api/profile":
            student_id = self.student_id()
            if not student_id:
                self.send_json(400, {"error": "학번을 입력하세요."})
                return
            try:
                profile = read_json(student_path(student_id, PROFILE_DIR))
                if not isinstance(profile, dict):
                    self.send_json(404, {"error": "등록된 프로필이 없습니다."})
                    return
                self.send_json(200, profile)
            except (OSError, json.JSONDecodeError, ValueError) as error:
                self.send_json(500, {"error": str(error)})
            return

        if parsed.path == "/api/history":
            student_id = self.student_id()
            if not student_id:
                self.send_json(400, {"error": "학번을 입력하세요."})
                return
            try:
                history = read_json(student_path(student_id, HISTORY_DIR))
                self.send_json(200, history if isinstance(history, list) else [])
            except (OSError, json.JSONDecodeError, ValueError) as error:
                self.send_json(500, {"error": str(error)})
            return

        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/profile":
            try:
                profile = self.read_json()
                if not isinstance(profile, dict):
                    raise ValueError("프로필은 JSON 객체여야 합니다.")
                student_id = str(profile.get("studentId", "")).strip()
                if not student_id:
                    raise ValueError("학번을 입력하세요.")
                if not str(profile.get("name", "")).strip():
                    raise ValueError("이름을 입력하세요.")
                write_json(student_path(student_id, PROFILE_DIR), profile)
                history_path = student_path(student_id, HISTORY_DIR)
                if not os.path.exists(history_path):
                    write_json(history_path, [])
                self.send_json(200, profile)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                self.send_json(400, {"error": str(error)})
            except OSError as error:
                self.send_json(500, {"error": str(error)})
            return

        if parsed.path == "/api/counsel":
            try:
                request_data = self.read_json()
                question = request_data.get("question")
                student_id = str(request_data.get("studentId", "")).strip()
                if not isinstance(question, str) or not question.strip():
                    raise ValueError("질문을 입력하세요.")
                if not student_id:
                    raise ValueError("학번을 입력하세요.")
                profile_path = student_path(student_id, PROFILE_DIR)
                history_path = student_path(student_id, HISTORY_DIR)
                profile = read_json(profile_path)
                history = read_json(history_path)
                if not isinstance(profile, dict):
                    raise ValueError("먼저 프로필을 저장하세요.")
                if not isinstance(history, list):
                    history = []
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                self.send_json(400, {"error": str(error)})
                return

            previous = "\n".join(
                "[{0}] 질문: {1}\n답변: {2}".format(
                    item.get("time", ""), item.get("question", ""), item.get("answer", "")
                )
                for item in history if isinstance(item, dict)
            )
            prompt = (
                "학생 프로필:\n" + json.dumps(profile, ensure_ascii=False) +
                "\n\n이전 상담 기록:\n" + (previous or "없음") +
                "\n\n이전 상담 기록을 참고하여 다음 질문에 답하세요.\n학생 질문:\n" + question
            )
            ollama_request = urllib.request.Request(
                OLLAMA_URL,
                data=json.dumps({
                    "model": "qwen3.5:4b",
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(ollama_request, timeout=180) as response:
                    result = json.load(response)
                answer = result["message"]["content"]
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, KeyError, TypeError) as error:
                self.send_json(502, {"error": "Ollama 응답을 받을 수 없습니다: " + str(error)})
                return

            try:
                with history_lock:
                    latest = read_json(history_path)
                    if not isinstance(latest, list):
                        latest = []
                    latest.append({
                        "time": datetime.now().astimezone().isoformat(),
                        "studentId": student_id,
                        "question": question,
                        "answer": answer,
                    })
                    write_json(history_path, latest)
            except OSError as error:
                self.send_json(500, {"error": str(error)})
                return
            self.send_json(200, {"answer": answer})
            return

        self.send_json(404, {"error": "not found"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
    print("Counsel server running on http://localhost:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
