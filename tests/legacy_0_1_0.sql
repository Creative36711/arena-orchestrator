-- Дамп базы, созданной кодом версии 0.1.0 (коммит a86f237). Данные вымышленные.
BEGIN TRANSACTION;
CREATE TABLE applied_results (
                project_id TEXT NOT NULL,
                mission_id TEXT NOT NULL,
                result_type TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, fingerprint)
            );
INSERT INTO "applied_results" VALUES('legacy-done','m-done','mission_proposal','1a7af277f086e535fd534a27e1c4a37d5f86236718fd884f78bd01c562e483e3','2026-12-22T17:03:44.790882+00:00');
INSERT INTO "applied_results" VALUES('legacy-done','m-done','executor_result','e36af6f8c63d55ede436c70ecc03889d2e894870ea1f471eb76d5c5eeee9a293','2026-12-22T17:03:44.792926+00:00');
INSERT INTO "applied_results" VALUES('legacy-done','m-done','auditor_result','c9dfc3c619e30d430368130e1f2755e5d3ad94e1a265b18e8890dedc4c258061','2026-12-22T17:03:44.794882+00:00');
INSERT INTO "applied_results" VALUES('legacy-done','m-done','final_acceptance','fc0d070b882cd579b3a9276d69f7c21ac20fcfed1049fee055a3bf7e06055fb1','2026-12-22T17:03:44.796830+00:00');
INSERT INTO "applied_results" VALUES('legacy-active','m-active','mission_proposal','5a8dfc51d5c9b1060d61a9050b9ae84b1c5a43211ed151acab6c3f632b909c67','2026-12-22T17:03:44.801876+00:00');
INSERT INTO "applied_results" VALUES('legacy-active','m-active','executor_result','2a062a7b34a96a216819d1158dfc15fba0e5cb6514a22d6886e7a96f62901554','2026-12-22T17:03:44.803787+00:00');
INSERT INTO "applied_results" VALUES('legacy-active','m-active','auditor_result','5eebbbabedd940a8997460a8087145f577e171906bc07bda4ed189cd8840b1f1','2026-12-22T17:03:44.805742+00:00');
INSERT INTO "applied_results" VALUES('legacy-active','m-active','executor_result','147d6342571a459181c00a6b828ab1253145c8a802f159982f8ed3a2cf54a771','2026-12-22T17:03:44.807841+00:00');
CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                mission_id TEXT,
                event_type TEXT NOT NULL,
                stage_from TEXT,
                stage_to TEXT,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
INSERT INTO "events" VALUES(1,'legacy-done',NULL,'project_created',NULL,NULL,'{"name": "Завершённый", "repo_url": "https://example.invalid/done"}','2026-12-22T17:03:44.786848+00:00');
INSERT INTO "events" VALUES(2,'legacy-done','m-done','mission_started',NULL,'mission_proposal','{}','2026-12-22T17:03:44.788839+00:00');
INSERT INTO "events" VALUES(3,'legacy-done','m-done','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Приветствие", "cards": ["card-1"]}','2026-12-22T17:03:44.790854+00:00');
INSERT INTO "events" VALUES(4,'legacy-done','m-done','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 1, "sha": "0123456789abcdef0123456789abcdef01234567"}','2026-12-22T17:03:44.792901+00:00');
INSERT INTO "events" VALUES(5,'legacy-done','m-done','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "card-1", "attempt": 1, "sha": "0123456789abcdef0123456789abcdef01234567"}','2026-12-22T17:03:44.794858+00:00');
INSERT INTO "events" VALUES(6,'legacy-done','m-done','final_acceptance_applied','awaiting_final_acceptance','completed','{"decision": "accept", "remarks": []}','2026-12-22T17:03:44.796808+00:00');
INSERT INTO "events" VALUES(7,'legacy-active',NULL,'project_created',NULL,NULL,'{"name": "Незавершённый", "repo_url": "https://example.invalid/active"}','2026-12-22T17:03:44.798435+00:00');
INSERT INTO "events" VALUES(8,'legacy-active','m-active','mission_started',NULL,'mission_proposal','{}','2026-12-22T17:03:44.800060+00:00');
INSERT INTO "events" VALUES(9,'legacy-active','m-active','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Прощание", "cards": ["card-1"]}','2026-12-22T17:03:44.801851+00:00');
INSERT INTO "events" VALUES(10,'legacy-active','m-active','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 1, "sha": "0123456789abcdef0123456789abcdef01234567"}','2026-12-22T17:03:44.803763+00:00');
INSERT INTO "events" VALUES(11,'legacy-active','m-active','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "card-1", "attempt": 1, "remarks": ["Нет теста"]}','2026-12-22T17:03:44.805717+00:00');
INSERT INTO "events" VALUES(12,'legacy-active','m-active','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 2, "sha": "fedcba9876543210fedcba9876543210fedcba98"}','2026-12-22T17:03:44.807813+00:00');
INSERT INTO "events" VALUES(13,'legacy-active','m-active','paused','awaiting_auditor','awaiting_auditor','{"card_index": 0, "attempt": 2}','2026-12-22T17:03:44.809737+00:00');
CREATE TABLE missions (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id),
                goal TEXT,
                cards_json TEXT,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                current_card_index INTEGER NOT NULL DEFAULT 0,
                attempt INTEGER NOT NULL DEFAULT 1,
                paused INTEGER NOT NULL DEFAULT 0,
                pending_sha TEXT,
                pending_summary TEXT,
                pending_files_json TEXT,
                clarification_question TEXT,
                accepted_cards_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
INSERT INTO "missions" VALUES('m-done','legacy-done','Приветствие','[{"id": "card-1", "title": "Виджет", "description": "Создать greet()", "criteria": ["Есть тест"], "code_change": true}]','completed','completed',0,1,0,NULL,NULL,NULL,NULL,'[{"card_id": "card-1", "attempt": 1, "sha": "0123456789abcdef0123456789abcdef01234567"}]','2026-12-22T17:03:44.788745+00:00','2026-12-22T17:03:44.796758+00:00');
INSERT INTO "missions" VALUES('m-active','legacy-active','Прощание','[{"id": "card-1", "title": "Виджет", "description": "Создать greet()", "criteria": ["Есть тест"], "code_change": true}]','active','awaiting_auditor',0,2,1,'fedcba9876543210fedcba9876543210fedcba98','Готово','["widget.py"]',NULL,'[]','2026-12-22T17:03:44.800009+00:00','2026-12-22T17:03:44.809696+00:00');
CREATE TABLE projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                repo_url TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
INSERT INTO "projects" VALUES('legacy-done','Завершённый','https://example.invalid/done','2026-12-22T17:03:44.786746+00:00');
INSERT INTO "projects" VALUES('legacy-active','Незавершённый','https://example.invalid/active','2026-12-22T17:03:44.798395+00:00');
CREATE TABLE settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
INSERT INTO "settings" VALUES('selected_project_id','legacy-active');
CREATE INDEX idx_missions_project
                ON missions(project_id, status);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',13);
COMMIT;
