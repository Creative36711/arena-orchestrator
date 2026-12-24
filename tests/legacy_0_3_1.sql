-- Дамп базы, созданной кодом версии 0.3.1 (коммит 0144293). Данные вымышленные.
BEGIN TRANSACTION;
CREATE TABLE answers (
        step_id TEXT PRIMARY KEY REFERENCES steps(id),
        fingerprint TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
INSERT INTO "answers" VALUES('step-1-d3c6a6335f30451c','25e1306f4d7273efa53b086d42f48e6f686f504e1c8fc07ab7c37c61504d5d00','{"type": "mission_proposal", "project_id": "explained", "mission_id": "explained-1", "step_id": "step-1-d3c6a6335f30451c", "goal": "Добавить приветствие", "cards": [{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-23T19:38:42.065689+00:00');
INSERT INTO "answers" VALUES('step-2-f4216f1614884ec3','8cae30cc6fc127dbe8e55bcaa8c2612f0c96ce22fa6ed435e218905752504638','{"type": "executor_result", "project_id": "explained", "mission_id": "explained-1", "step_id": "step-2-f4216f1614884ec3", "card_id": "report", "attempt": 1, "summary": "Готово", "files_changed": [], "result_text": "Токен лежит в app.py. Пример ключа: abc"}','2026-12-23T19:38:42.068613+00:00');
INSERT INTO "answers" VALUES('step-3-bcf4a021866940f5','7a7b699355be03be574f9b3aa1046088dfcb7a7e92ff21d644db56fdfec98ba5','{"type": "auditor_result", "project_id": "explained", "mission_id": "explained-1", "step_id": "step-3-bcf4a021866940f5", "card_id": "report", "attempt": 1, "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Исправить"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": [{"description": "Токен в app.py, строка 3", "concerns": "text"}, {"description": "Чей-то ключ", "concerns": "unclear"}], "resolved_security_issues": []}','2026-12-23T19:38:42.071973+00:00');
INSERT INTO "answers" VALUES('step-4-926d4b5819de48c6','b4b2488520b9048e919bcabb98f8a26fc97b53a9ed21279ba7ffb1db14fcaaa3','{"type": "executor_result", "project_id": "explained", "mission_id": "explained-1", "step_id": "step-4-926d4b5819de48c6", "card_id": "report", "attempt": 2, "summary": "Готово", "files_changed": [], "result_text": "Отчёт без токена и ключа"}','2026-12-23T19:38:42.081577+00:00');
INSERT INTO "answers" VALUES('step-5-1a0d2e17096c4df9','02f6752d1e7c22e5bb93827b6496c57c8c3493e6f60721bf85115bba8f8f2897','{"type": "auditor_result", "project_id": "explained", "mission_id": "explained-1", "step_id": "step-5-1a0d2e17096c4df9", "card_id": "report", "attempt": 2, "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [{"id": "remark-1", "basis": "Проверено запуском"}], "clarification_question": null, "critical_security_issues": [], "resolved_security_issues": [{"id": "sec-1", "basis": "Проверено запуском"}, {"id": "sec-2", "basis": "Проверено запуском"}]}','2026-12-23T19:38:42.085501+00:00');
INSERT INTO "answers" VALUES('step-1-5b5582b9fdf14908','0435fefd3ab8287c1eb02dddc0c2bce64e7def12d426c310515cf6dd55428c78','{"type": "mission_proposal", "project_id": "lost", "mission_id": "lost-1", "step_id": "step-1-5b5582b9fdf14908", "goal": "Добавить приветствие", "cards": [{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-23T19:38:42.092009+00:00');
INSERT INTO "answers" VALUES('step-2-b1f309eaeaf44e6a','9a994469d7b7f640ccb1910360cda42c879316f12efad75ff7131a8fc48dbeb3','{"type": "executor_result", "project_id": "lost", "mission_id": "lost-1", "step_id": "step-2-b1f309eaeaf44e6a", "card_id": "report", "attempt": 1, "summary": "Готово", "files_changed": [], "result_text": "Ключ сервиса: abc"}','2026-12-23T19:38:42.095081+00:00');
INSERT INTO "answers" VALUES('step-3-a2e4e33eb36b4b1b','1018e5ff4b5edd0f40ddd44e4eda2a3f10ee5f6b78f1782eb482ab5e33317d11','{"type": "auditor_result", "project_id": "lost", "mission_id": "lost-1", "step_id": "step-3-a2e4e33eb36b4b1b", "card_id": "report", "attempt": 1, "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Исправить"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": [{"description": "Ключ сервиса", "concerns": "text"}], "resolved_security_issues": []}','2026-12-23T19:38:42.098444+00:00');
INSERT INTO "answers" VALUES('step-1-67234097ad5e4e87','b787b4342843ab48477e68848003809fd5fa4586b65e25095bb94768caa1a449','{"type": "mission_proposal", "project_id": "lost", "mission_id": "lost-2", "step_id": "step-1-67234097ad5e4e87", "goal": "Добавить приветствие", "cards": [{"id": "fix", "title": "Карточка fix", "description": "Описание fix", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]}','2026-12-23T19:38:42.112506+00:00');
INSERT INTO "answers" VALUES('step-2-3ce08f6e749e430a','45d75b2b21be19a3479131910d889313919c137b7a0af560b1e676b3993ecf34','{"type": "executor_result", "project_id": "lost", "mission_id": "lost-2", "step_id": "step-2-3ce08f6e749e430a", "card_id": "fix", "attempt": 1, "summary": "Готово", "files_changed": ["widget.py"], "sha": "f225d063d04f93767cf810857d2b91ad18f5e5bc", "branch": "work", "pushed": true}','2026-12-23T19:38:42.117110+00:00');
CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL,
        mission_id TEXT,
        event_type TEXT NOT NULL,
        stage_from TEXT,
        stage_to TEXT,
        details_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    , answer_step_id TEXT REFERENCES answers(step_id));
INSERT INTO "events" VALUES(1,'explained',NULL,'project_created',NULL,NULL,'{"name": "Пояснения", "repo_url": "https://example.invalid/fictional-widget"}','2026-12-23T19:38:42.061207+00:00',NULL);
INSERT INTO "events" VALUES(2,'explained','explained-1','mission_started',NULL,'mission_proposal','{"goal": "Описать виджет", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-d3c6a6335f30451c"}','2026-12-23T19:38:42.063186+00:00',NULL);
INSERT INTO "events" VALUES(3,'explained','explained-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["report"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-f4216f1614884ec3"}','2026-12-23T19:38:42.066122+00:00','step-1-d3c6a6335f30451c');
INSERT INTO "events" VALUES(4,'explained','explained-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "report", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-bcf4a021866940f5"}','2026-12-23T19:38:42.068999+00:00','step-2-f4216f1614884ec3');
INSERT INTO "events" VALUES(5,'explained','explained-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "report", "attempt": 1, "audited_step_id": "step-2-f4216f1614884ec3", "sha": null, "opened_security_issues": ["sec-1", "sec-2"], "closed_security_issues": [], "next_step_id": "step-4-926d4b5819de48c6"}','2026-12-23T19:38:42.072474+00:00','step-3-bcf4a021866940f5');
INSERT INTO "events" VALUES(6,'explained',NULL,'issue_type_set',NULL,NULL,'{"issue": "sec-1", "concerns": "text", "previous": "text", "reason": "Токен отозван"}','2026-12-23T19:38:42.074427+00:00',NULL);
INSERT INTO "events" VALUES(7,'explained',NULL,'issue_type_set',NULL,NULL,'{"issue": "sec-2", "concerns": "text", "previous": "unclear", "reason": "Ключ вымышленный"}','2026-12-23T19:38:42.076404+00:00',NULL);
INSERT INTO "events" VALUES(8,'explained',NULL,'issue_type_set',NULL,NULL,'{"issue": "sec-2", "concerns": "text", "previous": "text", "reason": "Пример убрали и из справки"}','2026-12-23T19:38:42.078513+00:00',NULL);
INSERT INTO "events" VALUES(9,'explained','explained-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "report", "attempt": 2, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-5-1a0d2e17096c4df9"}','2026-12-23T19:38:42.081990+00:00','step-4-926d4b5819de48c6');
INSERT INTO "events" VALUES(10,'explained','explained-1','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "report", "attempt": 2, "audited_step_id": "step-4-926d4b5819de48c6", "sha": null, "opened_security_issues": [], "closed_security_issues": ["sec-1", "sec-2"], "next_step_id": "step-6-aae4547051a74dbb"}','2026-12-23T19:38:42.085942+00:00','step-5-1a0d2e17096c4df9');
INSERT INTO "events" VALUES(11,'lost',NULL,'project_created',NULL,NULL,'{"name": "Потерянная запись", "repo_url": "https://example.invalid/fictional-widget-2"}','2026-12-23T19:38:42.088180+00:00',NULL);
INSERT INTO "events" VALUES(12,'lost','lost-1','mission_started',NULL,'mission_proposal','{"goal": "Описать виджет", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-5b5582b9fdf14908"}','2026-12-23T19:38:42.089839+00:00',NULL);
INSERT INTO "events" VALUES(13,'lost','lost-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["report"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-b1f309eaeaf44e6a"}','2026-12-23T19:38:42.092241+00:00','step-1-5b5582b9fdf14908');
INSERT INTO "events" VALUES(14,'lost','lost-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "report", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-a2e4e33eb36b4b1b"}','2026-12-23T19:38:42.095403+00:00','step-2-b1f309eaeaf44e6a');
INSERT INTO "events" VALUES(15,'lost','lost-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "report", "attempt": 1, "audited_step_id": "step-2-b1f309eaeaf44e6a", "sha": null, "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-1c4a08aeb288445a"}','2026-12-23T19:38:42.098854+00:00','step-3-a2e4e33eb36b4b1b');
INSERT INTO "events" VALUES(16,'lost',NULL,'issue_type_set',NULL,NULL,'{"issue": "sec-1", "concerns": "both", "previous": "text", "reason": "Есть и в config.py", "added_issue": "sec-2"}','2026-12-23T19:38:42.102144+00:00',NULL);
INSERT INTO "events" VALUES(17,'lost',NULL,'issue_type_set',NULL,NULL,'{"issue": "sec-1", "concerns": "code", "previous": "text", "reason": "Ключ отозван"}','2026-12-23T19:38:42.104545+00:00',NULL);
INSERT INTO "events" VALUES(18,'lost','lost-1','stopped_by_owner','awaiting_executor','stopped','{"reason": "Нужна карточка с кодом", "cancelled_step_id": "step-4-1c4a08aeb288445a"}','2026-12-23T19:38:42.106821+00:00',NULL);
INSERT INTO "events" VALUES(19,'lost','lost-2','mission_started',NULL,'mission_proposal','{"goal": "Описать виджет", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-67234097ad5e4e87"}','2026-12-23T19:38:42.109045+00:00',NULL);
INSERT INTO "events" VALUES(20,'lost','lost-2','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["fix"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-3ce08f6e749e430a"}','2026-12-23T19:38:42.113019+00:00','step-1-67234097ad5e4e87');
INSERT INTO "events" VALUES(21,'lost','lost-2','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "fix", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "f225d063d04f93767cf810857d2b91ad18f5e5bc", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-89cc534c2fc24317"}','2026-12-23T19:38:42.117549+00:00','step-2-3ce08f6e749e430a');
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
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    , owner_goal TEXT, base_sha TEXT, clarifications_used INTEGER NOT NULL DEFAULT 0, stop_kind TEXT, stop_reason TEXT);
INSERT INTO "missions" VALUES('explained-1','explained','Добавить приветствие','[{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','active','awaiting_final_acceptance',0,2,0,'2026-12-23T19:38:42.062936+00:00','2026-12-23T19:38:42.085729+00:00','Описать виджет','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
INSERT INTO "missions" VALUES('lost-1','lost','Добавить приветствие','[{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','stopped','stopped',0,2,0,'2026-12-23T19:38:42.089680+00:00','2026-12-23T19:38:42.106721+00:00','Описать виджет','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,'owner','Нужна карточка с кодом');
INSERT INTO "missions" VALUES('lost-2','lost','Добавить приветствие','[{"id": "fix", "title": "Карточка fix", "description": "Описание fix", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]','active','awaiting_auditor',0,1,0,'2026-12-23T19:38:42.108631+00:00','2026-12-23T19:38:42.117317+00:00','Описать виджет','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        repo_url TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
INSERT INTO "projects" VALUES('explained','Пояснения','https://example.invalid/fictional-widget','2026-12-23T19:38:42.061116+00:00');
INSERT INTO "projects" VALUES('lost','Потерянная запись','https://example.invalid/fictional-widget-2','2026-12-23T19:38:42.088066+00:00');
CREATE TABLE security_issues (
        project_id TEXT NOT NULL REFERENCES projects(id),
        number INTEGER NOT NULL,
        mission_id TEXT NOT NULL REFERENCES missions(id),
        card_id TEXT,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
        opened_step_id TEXT NOT NULL REFERENCES answers(step_id),
        opened_sha TEXT,
        opened_at TEXT NOT NULL,
        closed_step_id TEXT REFERENCES answers(step_id),
        closed_sha TEXT,
        closed_basis TEXT,
        closed_at TEXT, concerns TEXT NOT NULL DEFAULT 'unclear' CHECK (concerns IN ('code', 'text', 'unclear')), concerns_reason TEXT,
        PRIMARY KEY (project_id, number),
        CHECK ((status = 'closed') = (closed_step_id IS NOT NULL AND closed_basis IS NOT NULL))
    );
INSERT INTO "security_issues" VALUES('explained',1,'explained-1','report','Токен в app.py, строка 3','closed','step-3-bcf4a021866940f5',NULL,'2026-12-23T19:38:42.072209+00:00','step-5-1a0d2e17096c4df9',NULL,'Проверено запуском','2026-12-23T19:38:42.085668+00:00','text','Токен отозван');
INSERT INTO "security_issues" VALUES('explained',2,'explained-1','report','Чей-то ключ','closed','step-3-bcf4a021866940f5',NULL,'2026-12-23T19:38:42.072282+00:00','step-5-1a0d2e17096c4df9',NULL,'Проверено запуском','2026-12-23T19:38:42.085714+00:00','text','Пример убрали и из справки');
INSERT INTO "security_issues" VALUES('lost',1,'lost-1','report','Ключ сервиса','open','step-3-a2e4e33eb36b4b1b',NULL,'2026-12-23T19:38:42.098649+00:00',NULL,NULL,NULL,NULL,'code','Ключ отозван');
INSERT INTO "security_issues" VALUES('lost',2,'lost-1','report','Ключ сервиса','open','step-3-a2e4e33eb36b4b1b',NULL,'2026-12-23T19:38:42.098649+00:00',NULL,NULL,NULL,NULL,'code','Есть и в config.py');
CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
CREATE TABLE steps (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id),
        mission_id TEXT NOT NULL REFERENCES missions(id),
        number INTEGER NOT NULL,
        stage TEXT NOT NULL,
        card_index INTEGER,
        attempt INTEGER,
        audited_step_id TEXT REFERENCES steps(id),
        status TEXT NOT NULL CHECK (status IN ('open', 'answered', 'cancelled')),
        created_at TEXT NOT NULL,
        closed_at TEXT,
        UNIQUE (mission_id, number),
        CHECK (stage NOT IN ('awaiting_auditor', 'awaiting_clarification') OR audited_step_id IS NOT NULL)
    );
INSERT INTO "steps" VALUES('step-1-d3c6a6335f30451c','explained','explained-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T19:38:42.063093+00:00','2026-12-23T19:38:42.065782+00:00');
INSERT INTO "steps" VALUES('step-2-f4216f1614884ec3','explained','explained-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T19:38:42.066043+00:00','2026-12-23T19:38:42.068704+00:00');
INSERT INTO "steps" VALUES('step-3-bcf4a021866940f5','explained','explained-1',3,'awaiting_auditor',0,1,'step-2-f4216f1614884ec3','answered','2026-12-23T19:38:42.068861+00:00','2026-12-23T19:38:42.072098+00:00');
INSERT INTO "steps" VALUES('step-4-926d4b5819de48c6','explained','explained-1',4,'awaiting_executor',0,2,NULL,'answered','2026-12-23T19:38:42.072385+00:00','2026-12-23T19:38:42.081692+00:00');
INSERT INTO "steps" VALUES('step-5-1a0d2e17096c4df9','explained','explained-1',5,'awaiting_auditor',0,2,'step-4-926d4b5819de48c6','answered','2026-12-23T19:38:42.081851+00:00','2026-12-23T19:38:42.085607+00:00');
INSERT INTO "steps" VALUES('step-6-aae4547051a74dbb','explained','explained-1',6,'awaiting_final_acceptance',NULL,NULL,NULL,'open','2026-12-23T19:38:42.085820+00:00',NULL);
INSERT INTO "steps" VALUES('step-1-5b5582b9fdf14908','lost','lost-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T19:38:42.089777+00:00','2026-12-23T19:38:42.092080+00:00');
INSERT INTO "steps" VALUES('step-2-b1f309eaeaf44e6a','lost','lost-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T19:38:42.092196+00:00','2026-12-23T19:38:42.095183+00:00');
INSERT INTO "steps" VALUES('step-3-a2e4e33eb36b4b1b','lost','lost-1',3,'awaiting_auditor',0,1,'step-2-b1f309eaeaf44e6a','answered','2026-12-23T19:38:42.095336+00:00','2026-12-23T19:38:42.098563+00:00');
INSERT INTO "steps" VALUES('step-4-1c4a08aeb288445a','lost','lost-1',4,'awaiting_executor',0,2,NULL,'cancelled','2026-12-23T19:38:42.098793+00:00','2026-12-23T19:38:42.106457+00:00');
INSERT INTO "steps" VALUES('step-1-67234097ad5e4e87','lost','lost-2',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T19:38:42.108785+00:00','2026-12-23T19:38:42.112631+00:00');
INSERT INTO "steps" VALUES('step-2-3ce08f6e749e430a','lost','lost-2',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T19:38:42.112842+00:00','2026-12-23T19:38:42.117235+00:00');
INSERT INTO "steps" VALUES('step-3-89cc534c2fc24317','lost','lost-2',3,'awaiting_auditor',0,1,'step-2-3ce08f6e749e430a','open','2026-12-23T19:38:42.117448+00:00',NULL);
CREATE UNIQUE INDEX one_active_mission ON missions(project_id) WHERE status = 'active';
CREATE UNIQUE INDEX one_open_step ON steps(mission_id) WHERE status = 'open';
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',21);
COMMIT;
-- Метки в заголовке файла iterdump() не сохраняет.
PRAGMA application_id = 1095913298;
PRAGMA user_version = 3;
