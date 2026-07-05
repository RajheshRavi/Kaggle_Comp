import os
import sqlite3
import time
import yaml
import requests
import feedparser
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, Optional

import json
import re
from datetime import datetime, timedelta

class AgentRequest(BaseModel):
    message: str

app = FastAPI(title="Automation Routine Service")

CONFIG_PATH = os.getenv("CONFIG_PATH", "/app/config/config.yaml")


def get_config():
    if not os.path.exists(CONFIG_PATH):
        return {
            "ollama": {"base_url": "http://ollama:11434", "model": "llama3"},
            "automation": {
                "db_path": "/app/data/todo.db",
                "news_feeds": ["https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"],
            },
        }
    with open(CONFIG_PATH, "r") as f:
        return yaml.safe_load(f)


# SQLite Helpers
def get_db_conn():
    config = get_config()
    db_path = config["automation"].get("db_path", "/app/data/todo.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


@app.on_event("startup")
def startup_db():
    config = get_config()
    db_path = config["automation"].get("db_path", "/app/data/todo.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS todos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            due_date TEXT,
            priority INTEGER DEFAULT 2,
            completed INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()


# Models
class TodoItem(BaseModel):
    id: int
    title: str
    description: str
    due_date: str
    priority: int
    completed: bool


class TodoCreate(BaseModel):
    title: str
    description: Optional[str] = ""
    due_date: Optional[str] = ""
    priority: Optional[int] = 2


class TodoUpdate(BaseModel):
    title: str
    description: Optional[str] = ""
    due_date: Optional[str] = ""
    priority: Optional[int] = 2
    completed: bool


# In-Memory Cache for News summaries to keep dashboard fast
NEWS_CACHE = {"timestamp": 0.0, "data": []}
CACHE_TTL = 3600  # 1 hour cache


def clean_html(html_text):
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    return soup.get_text()


# --- ToDo CRUD Endpoints ---


@app.get("/todo", response_model=List[TodoItem])
def get_todos():
    conn = get_db_conn()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM todos ORDER BY completed ASC, priority DESC, due_date ASC"
    )
    rows = cursor.fetchall()
    conn.close()

    todos = []
    for r in rows:
        todos.append(
            TodoItem(
                id=r["id"],
                title=r["title"],
                description=r["description"] or "",
                due_date=r["due_date"] or "",
                priority=r["priority"],
                completed=bool(r["completed"]),
            )
        )
    return todos


@app.post("/todo", response_model=TodoItem)
def create_todo(payload: TodoCreate):
    conn = get_db_conn()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO todos (title, description, due_date, priority, completed) VALUES (?, ?, ?, ?, 0)",
        (payload.title, payload.description, payload.due_date, payload.priority),
    )
    conn.commit()
    inserted_id = cursor.lastrowid
    conn.close()

    return TodoItem(
        id=inserted_id,
        title=payload.title,
        description=payload.description or "",
        due_date=payload.due_date or "",
        priority=payload.priority,
        completed=False,
    )


@app.put("/todo/{todo_id}", response_model=TodoItem)
def update_todo(todo_id: int, payload: TodoUpdate):
    conn = get_db_conn()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE todos SET title = ?, description = ?, due_date = ?, priority = ?, completed = ? WHERE id = ?",
        (
            payload.title,
            payload.description,
            payload.due_date,
            payload.priority,
            int(payload.completed),
            todo_id,
        ),
    )
    conn.commit()
    conn.close()

    return TodoItem(
        id=todo_id,
        title=payload.title,
        description=payload.description or "",
        due_date=payload.due_date or "",
        priority=payload.priority,
        completed=payload.completed,
    )


@app.delete("/todo/{todo_id}")
def delete_todo(todo_id: int):
    conn = get_db_conn()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
    conn.commit()
    conn.close()
    return {"status": "success", "message": f"Deleted task {todo_id}"}


# --- News Ingestion & Summary ---


@app.get("/news")
def get_news_summaries():
    global NEWS_CACHE
    now = time.time()

    # Check if cache is still fresh
    if NEWS_CACHE["data"] and (now - NEWS_CACHE["timestamp"] < CACHE_TTL):
        return NEWS_CACHE["data"]

    config = get_config()
    feeds = config["automation"].get("news_feeds", [])
    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://ollama:11434")
    model = ollama_cfg.get("model", "llama3")

    articles = []

    for feed_url in feeds:
        try:
            parsed = feedparser.parse(feed_url)
            # Fetch top 5 entries
            for entry in parsed.entries[:5]:
                title = entry.get("title", "")
                link = entry.get("link", "")
                desc = clean_html(
                    entry.get("summary", "") or entry.get("description", "")
                )

                # Use LLM to summarize the article in a single engaging sentence
                summary = desc
                try:
                    prompt = (
                        f"Summarize this news article title and description in a single, short sentence under 25 words.\n"
                        f"Title: {title}\n"
                        f"Description: {desc[:250]}\n\n"
                        f"Summary:"
                    )
                    r = requests.post(
                        f"{ollama_url}/api/generate",
                        json={"model": model, "prompt": prompt, "stream": False},
                        timeout=180,
                    )
                    if r.status_code == 200:
                        summary = r.json().get("response", "").strip()
                except Exception as e:
                    print(f"Error compiling news summary: {e}")

                articles.append({"title": title, "link": link, "summary": summary})
        except Exception as e:
            print(f"Error reading news feed {feed_url}: {e}")

    if articles:
        NEWS_CACHE["timestamp"] = now
        NEWS_CACHE["data"] = articles

    return articles


# --- Task Scheduler / AI Planning ---


@app.post("/prioritize")
def prioritize_tasks():
    config = get_config()
    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://ollama:11434")
    model = ollama_cfg.get("model", "llama3")

    # Get active tasks
    conn = get_db_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM todos WHERE completed = 0 ORDER BY priority DESC")
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        return {
            "plan": "You have no active tasks to prioritize! Keep up the good work."
        }

    # Format list for LLM
    task_strings = []
    for r in rows:
        priority_label = {1: "Low", 2: "Medium", 3: "High"}.get(r["priority"], "Medium")
        due = r["due_date"] if r["due_date"] else "No due date"
        task_strings.append(f"- {r['title']} (Priority: {priority_label}, Due: {due})")

    tasks_context = "\n".join(task_strings)

    prompt = (
        f"You are an expert personal productivity coach and scheduler assistant.\n"
        f"Here is the user's active to-do list:\n"
        f"{tasks_context}\n\n"
        f"Analyze these tasks and generate a plan:\n"
        f"1. Structure them into priority tiers (e.g. Focus First, Secondary Tasks, Backlog).\n"
        f"2. Suggest a recommended sequence or time blocking approach for today.\n"
        f"3. For the highest priority tasks, give 1-2 actionable tips on how to start or complete them efficiently.\n"
        f"Keep your response concise, well-structured, and highly encouraging."
    )

    try:
        r = requests.post(
            f"{ollama_url}/api/generate",
            json={"model": model, "prompt": prompt, "stream": False},
            timeout=200,
        )
        if r.status_code == 200:
            plan = r.json().get("response", "").strip()
            return {"plan": plan}
        else:
            return {
                "plan": f"Error: Ollama service returned status code {r.status_code}"
            }
    except Exception as e:
        return {
            "plan": f"Failed to connect to local Ollama service for prioritization: {str(e)}"
        }

def generate_story_plot(topic):

    config = get_config()

    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://ollama:11434")
    model = ollama_cfg.get("model", "llama3")

    prompt = f"""
Generate a short story plot about {topic}.

Include

Title

Characters

Beginning

Conflict

Ending

Keep it under 300 words.
"""

    r = requests.post(
        f"{ollama_url}/api/generate",
        json={
            "model": model,
            "prompt": prompt,
            "stream": False
        },
        timeout=200,
    )

    if r.status_code == 200:
        return r.json()["response"]

    return "Unable to generate story."

def create_reminder(title, hours):

    remind_time = datetime.now() + timedelta(hours=int(hours))

    return (
        f"Reminder scheduled for '{title}' at "
        f"{remind_time.strftime('%Y-%m-%d %H:%M')}"
    )   


def identify_intent(message: str):
    config = get_config()

    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://ollama:11434")
    model = ollama_cfg.get("model", "llama3")

    prompt = f"""
You are an AI automation assistant.

Read the user's request and return ONLY valid JSON.

You may return multiple actions.

Available actions:

create_todo
update_todo
delete_todo
list_todo
prioritize
latest_news
reminder
generate_story

JSON format:

{{
    "actions":[
        {{
            "intent":"create_todo",
            "title":"",
            "description":"",
            "due_date":"",
            "priority":2
        }}
    ]
}}

Examples

User:
Add Buy Milk tomorrow

Output

{{
    "actions":[
        {{
            "intent":"create_todo",
            "title":"Buy Milk",
            "description":"",
            "due_date":"tomorrow",
            "priority":2
        }}
    ]
}}

User:
Show latest news

Output

{{
    "actions":[
        {{
            "intent":"latest_news"
        }}
    ]
}}

User:
Prioritize my tasks

Output

{{
    "actions":[
        {{
            "intent":"prioritize"
        }}
    ]
}}

User:
Schedule meeting reminder in 3 hours

Output

{{
    "actions":[
        {{
            "intent":"reminder",
            "title":"Meeting",
            "hours":3
        }}
    ]
}}

User:
Write a story on Magic. Give me a sample plot and add it to my todo list.

Output

{{
    "actions":[
        {{
            "intent":"generate_story",
            "topic":"Magic"
        }},
        {{
            "intent":"create_todo",
            "title":"Write story on Magic",
            "description":"Use the generated sample plot.",
            "priority":2
        }}
    ]
}}

User:
{message}
"""

    r = requests.post(
        f"{ollama_url}/api/generate",
        json={
            "model": model,
            "prompt": prompt,
            "stream": False
        },
        timeout=200,
    )

    if r.status_code != 200:
        raise Exception(r.text)

    response = r.json()["response"].strip()

    match = re.search(r"\{.*\}", response, re.S)

    if not match:
        raise Exception("Could not parse JSON from Ollama.")

    return json.loads(match.group())

@app.post("/agent")
def automation_agent(request: AgentRequest):

    try:

        parsed = identify_intent(request.message)

        actions = parsed.get("actions", [])

        if not actions:
            return {
                "response": "I couldn't determine what action to perform."
            }

        responses = []

        story_plot = ""

        for action in actions:

            intent = action.get("intent")

            if intent == "create_todo":

                todo = TodoCreate(
                    title=action.get("title", ""),
                    description=action.get("description", ""),
                    due_date=action.get("due_date", ""),
                    priority=action.get("priority", 2),
                )

                created = create_todo(todo)

                responses.append(
                    f"✅ Todo created: {created.title}"
                )

            elif intent == "list_todo":

                todos = get_todos()

                if not todos:
                    responses.append("Todo list is empty.")

                else:

                    text = "Your Todo List\n\n"

                    for t in todos:

                        status = "✓" if t.completed else "•"

                        text += (
                            f"{status} {t.title} "
                            f"(Priority {t.priority})\n"
                        )

                    responses.append(text)

            elif intent == "prioritize":

                plan = prioritize_tasks()

                responses.append(plan["plan"])

            elif intent == "latest_news":

                news = get_news_summaries()

                if not news:
                    responses.append("No news available.")

                else:

                    text = "Latest News\n\n"

                    for article in news:

                        text += (
                            f"• {article['title']}\n"
                            f"{article['summary']}\n\n"
                        )

                    responses.append(text)

            elif intent == "generate_story":

                story_plot = generate_story_plot(
                    action.get("topic", "Magic")
                )

                responses.append(story_plot)

            elif intent == "reminder":

                reminder = create_reminder(
                    action.get("title", "Reminder"),
                    action.get("hours", 1),
                )

                responses.append(reminder)

            else:

                responses.append(
                    f"Unknown action '{intent}'"
                )

        return {
            "response": "\n\n".join(responses)
        }

    except Exception as e:

        return {
            "response": f"Automation failed: {str(e)}"
        }