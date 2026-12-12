# PulseFlow — Smart Social Media Scheduler & Analytics System

A zero-dependency, full-stack Python 3.12 + SQLite web application for planning, scheduling, publishing, and analyzing multi-platform social media content with AI-style copy optimization and data-driven best-time recommendations.

## Features
- **Overview Dashboard:** Real-time KPIs, engagement trends, AI-ranked best posting times, and upcoming queue.
- **Content Composer & Smart AI:** Multi-account targeting with live platform character-limit validation (`X`, `LinkedIn`, `Instagram`, `YouTube`), readability scoring, hashtag suggestions, rewrite variations, and 1-click best-time slot picker.
- **Interactive Content Calendar & Queue:** Monthly calendar view, status filtering (`Scheduled`, `Draft`, `Published`, `Failed`), immediate publish trigger, and post deletion.
- **Automated Publishing Engine:** Background worker thread that processes due posts in UTC, records engagement snapshots, and applies exponential backoff retries for transient errors.
- **Analytics & Reporting:** Cross-platform breakdown, impressions timeline, top-performing posts leaderboard, manual metric sync, and CSV report export.
- **Connected Accounts:** Manage OAuth sandbox connections and refresh tokens.

## Project Structure
- `app.py` — Application entry point (`python app.py`)
- `src/db.py` — SQLite schema, connection manager, and demo seed data
- `src/adapters.py` — `SocialPlatformAdapter` interface and `MockSocialAdapter`
- `src/smart_engine.py` — Best-time recommender and content optimizer
- `src/scheduler.py` — Background publishing & analytics sync worker
- `src/server.py` — REST JSON API and static file server
- `static/` — Responsive web UI (`index.html`, `styles.css`, `app.js`)
- `tests/test_system.py` — Unit and end-to-end HTTP integration tests

## Running Locally
```powershell
python app.py
```
Then open `http://127.0.0.1:8000` in your browser.

## Running Tests
```powershell
python -m unittest discover -s tests -v
```
