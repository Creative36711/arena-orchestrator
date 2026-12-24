-- Дамп базы, созданной кодом версии 0.3.0 (коммит 791d594). Данные вымышленные.
BEGIN TRANSACTION;
CREATE TABLE answers (
        step_id TEXT PRIMARY KEY REFERENCES steps(id),
        fingerprint TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
INSERT INTO "answers" VALUES('step-1-dcb72784dd2941dd','fffa2b91951f7e5910db540b336e09f77e9e8105aca5e5ae5fd60fd8a5d9fd47','{"type": "mission_proposal", "project_id": "named-text", "mission_id": "named-text-1", "step_id": "step-1-dcb72784dd2941dd", "goal": "Добавить приветствие", "cards": [{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-23T17:31:09.141759+00:00');
INSERT INTO "answers" VALUES('step-2-0887c20305804547','6d7294d20444efc80783114d183cbc6a018abec85ba4208a6b08b67031df3f83','{"type": "executor_result", "project_id": "named-text", "mission_id": "named-text-1", "step_id": "step-2-0887c20305804547", "card_id": "report", "attempt": 1, "summary": "Готово", "files_changed": [], "result_text": "Текст результата"}','2026-12-23T17:31:09.144480+00:00');
INSERT INTO "answers" VALUES('step-3-370e2d15ba714b4e','62cec008885d0fa4b1a05269892ba1b818f77410af5a5db2c008479dd151604f','{"type": "auditor_result", "project_id": "named-text", "mission_id": "named-text-1", "step_id": "step-3-370e2d15ba714b4e", "card_id": "report", "attempt": 1, "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Исправить"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": [{"description": "app.py, строка 10: eval от ввода", "concerns": "text"}], "resolved_security_issues": []}','2026-12-23T17:31:09.147552+00:00');
INSERT INTO "answers" VALUES('step-4-f784c28910e646ae','ac2fc4464ebf6abe8c280304b86a3842b16919e6f00cc0d6e5dd263aa70359a4','{"type": "executor_result", "project_id": "named-text", "mission_id": "named-text-1", "step_id": "step-4-f784c28910e646ae", "card_id": "report", "attempt": 2, "summary": "Готово", "files_changed": [], "result_text": "Исправленный текст"}','2026-12-23T17:31:09.150738+00:00');
INSERT INTO "answers" VALUES('step-5-d88a83bc82cd408e','3a8606e9272092a2b2bf147b472dbd44e4003dbb984a4b67b443b3839c2781de','{"type": "auditor_result", "project_id": "named-text", "mission_id": "named-text-1", "step_id": "step-5-d88a83bc82cd408e", "card_id": "report", "attempt": 2, "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [{"id": "remark-1", "basis": "Проверено запуском"}], "clarification_question": null, "critical_security_issues": [], "resolved_security_issues": [{"id": "sec-1", "basis": "Проверено запуском"}]}','2026-12-23T17:31:09.154043+00:00');
INSERT INTO "answers" VALUES('step-1-8c515b558b384eb0','26b5787d7922fcc34dcb1d85fbf1bf5cb629e165678e809f9f5526106c593122','{"type": "mission_proposal", "project_id": "named-code", "mission_id": "named-code-1", "step_id": "step-1-8c515b558b384eb0", "goal": "Добавить приветствие", "cards": [{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-23T17:31:09.161172+00:00');
INSERT INTO "answers" VALUES('step-2-97dca941066b45b3','2a01cbae171a37f73461eb368815f9c57bad182efe4381ed3bd7bfc18d3b02aa','{"type": "executor_result", "project_id": "named-code", "mission_id": "named-code-1", "step_id": "step-2-97dca941066b45b3", "card_id": "report", "attempt": 1, "summary": "Готово", "files_changed": [], "result_text": "Ключ сервиса: abc"}','2026-12-23T17:31:09.164794+00:00');
INSERT INTO "answers" VALUES('step-3-d41757fa52dc4af7','c6c2d25ca97a809fd925b7ccc049e58442e986c57ace12b4021783300af0f070','{"type": "auditor_result", "project_id": "named-code", "mission_id": "named-code-1", "step_id": "step-3-d41757fa52dc4af7", "card_id": "report", "attempt": 1, "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": [{"description": "Ключ сервиса в отчёте", "concerns": "code"}], "resolved_security_issues": []}','2026-12-23T17:31:09.168865+00:00');
INSERT INTO "answers" VALUES('step-4-f57ce5366d764bfe','9820ae941b459e61e33c4f3b9ae6b727d8122fb63e30b501744f8a416fed77e9','{"type": "final_acceptance", "project_id": "named-code", "mission_id": "named-code-1", "step_id": "step-4-f57ce5366d764bfe", "decision": "reject", "card_reviews": [{"card_id": "report", "result": "confirmed", "basis": "Проверил diff"}], "remarks": ["Ключ не убран"], "critical_security_issues": []}','2026-12-23T17:31:09.173379+00:00');
INSERT INTO "answers" VALUES('step-1-71e89734d7ed4ae9','48efc7b082ce20527a796c35a2679fa496ff0cb5c11105750e63b48bd8eb8d2d','{"type": "mission_proposal", "project_id": "named-code", "mission_id": "named-code-2", "step_id": "step-1-71e89734d7ed4ae9", "goal": "Добавить приветствие", "cards": [{"id": "fix", "title": "Карточка fix", "description": "Описание fix", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]}','2026-12-23T17:31:09.179972+00:00');
INSERT INTO "answers" VALUES('step-2-b4d353464e954eac','55b3ff264b6806d5fe7251f0de00dd6e109a25a64dec92e9ccd61485e4e725a9','{"type": "executor_result", "project_id": "named-code", "mission_id": "named-code-2", "step_id": "step-2-b4d353464e954eac", "card_id": "fix", "attempt": 1, "summary": "Готово", "files_changed": ["widget.py"], "sha": "25edb29f703084e7d76ac8974fc7e005eeb1c93c", "branch": "work", "pushed": true}','2026-12-23T17:31:09.183630+00:00');
INSERT INTO "answers" VALUES('step-1-16db8de13eda483b','2d9a310111e8dcb6228401fff3201f419337cbc3d4b4e6e94925a5d63128a333','{"type": "mission_proposal", "project_id": "done", "mission_id": "done-1", "step_id": "step-1-16db8de13eda483b", "goal": "Добавить приветствие", "cards": [{"id": "code", "title": "Карточка code", "description": "Описание code", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]}','2026-12-23T17:31:09.190978+00:00');
INSERT INTO "answers" VALUES('step-2-f9133586d1ba413c','6fe7fdc1e1fbb3c956ccf134dd5ca6679abbb1a5b363c68dacdcee69bc3fdff9','{"type": "executor_result", "project_id": "done", "mission_id": "done-1", "step_id": "step-2-f9133586d1ba413c", "card_id": "code", "attempt": 1, "summary": "Готово", "files_changed": ["widget.py"], "sha": "cb32bd945daf80dbb61ea710e5ac1ccdd0454d9a", "branch": "work", "pushed": true}','2026-12-23T17:31:09.194538+00:00');
INSERT INTO "answers" VALUES('step-3-b28ae6c242e94a3b','ef6651facca03dd074471bab51a52b89616c28408c662f64bb23d579afed2b95','{"type": "auditor_result", "project_id": "done", "mission_id": "done-1", "step_id": "step-3-b28ae6c242e94a3b", "card_id": "code", "attempt": 1, "sha": "cb32bd945daf80dbb61ea710e5ac1ccdd0454d9a", "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Исправить"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": [{"description": "Токен в app.py", "concerns": "unclear"}], "resolved_security_issues": []}','2026-12-23T17:31:09.198351+00:00');
INSERT INTO "answers" VALUES('step-4-b30de78e8eac4ea6','6a895ce33aa613738e50111e0916ac655f180c60124952a23d0ef92883cc4d44','{"type": "executor_result", "project_id": "done", "mission_id": "done-1", "step_id": "step-4-b30de78e8eac4ea6", "card_id": "code", "attempt": 2, "summary": "Готово", "files_changed": ["widget.py"], "sha": "58eb1926af4f8b488857cb7901a34010edfc7e61", "branch": "work", "pushed": true}','2026-12-23T17:31:09.204518+00:00');
INSERT INTO "answers" VALUES('step-5-97393ed6648d4423','fb326b1df2d695846b3214589fe82451f0dbbb58d616fc01c15feb61edf6017d','{"type": "auditor_result", "project_id": "done", "mission_id": "done-1", "step_id": "step-5-97393ed6648d4423", "card_id": "code", "attempt": 2, "sha": "58eb1926af4f8b488857cb7901a34010edfc7e61", "unavailable_commits": [], "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [{"id": "remark-1", "basis": "Проверено запуском"}], "clarification_question": null, "critical_security_issues": [], "resolved_security_issues": [{"id": "sec-1", "basis": "Проверено запуском"}]}','2026-12-23T17:31:09.208801+00:00');
INSERT INTO "answers" VALUES('step-6-f3340f1b44434697','55ae696d10c3531c7c53e2be76d0841aff88a223d1c60b703211fde5c839a7f2','{"type": "final_acceptance", "project_id": "done", "mission_id": "done-1", "step_id": "step-6-f3340f1b44434697", "decision": "accept", "card_reviews": [{"card_id": "code", "result": "confirmed", "basis": "Проверил diff"}], "remarks": [], "critical_security_issues": []}','2026-12-23T17:31:09.212921+00:00');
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
INSERT INTO "events" VALUES(1,'named-text',NULL,'project_created',NULL,NULL,'{"name": "Проект", "repo_url": "https://example.invalid/fictional-widget-named-text"}','2026-12-23T17:31:09.137074+00:00',NULL);
INSERT INTO "events" VALUES(2,'named-text','named-text-1','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-dcb72784dd2941dd"}','2026-12-23T17:31:09.139115+00:00',NULL);
INSERT INTO "events" VALUES(3,'named-text','named-text-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["report"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-0887c20305804547"}','2026-12-23T17:31:09.142093+00:00','step-1-dcb72784dd2941dd');
INSERT INTO "events" VALUES(4,'named-text','named-text-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "report", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-370e2d15ba714b4e"}','2026-12-23T17:31:09.144821+00:00','step-2-0887c20305804547');
INSERT INTO "events" VALUES(5,'named-text','named-text-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "report", "attempt": 1, "audited_step_id": "step-2-0887c20305804547", "sha": null, "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-f784c28910e646ae"}','2026-12-23T17:31:09.147982+00:00','step-3-370e2d15ba714b4e');
INSERT INTO "events" VALUES(6,'named-text','named-text-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "report", "attempt": 2, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-5-d88a83bc82cd408e"}','2026-12-23T17:31:09.151033+00:00','step-4-f784c28910e646ae');
INSERT INTO "events" VALUES(7,'named-text','named-text-1','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "report", "attempt": 2, "audited_step_id": "step-4-f784c28910e646ae", "sha": null, "opened_security_issues": [], "closed_security_issues": ["sec-1"], "next_step_id": "step-6-ed39065911f34f96"}','2026-12-23T17:31:09.154413+00:00','step-5-d88a83bc82cd408e');
INSERT INTO "events" VALUES(8,'named-code',NULL,'project_created',NULL,NULL,'{"name": "Проект", "repo_url": "https://example.invalid/fictional-widget-named-code"}','2026-12-23T17:31:09.156070+00:00',NULL);
INSERT INTO "events" VALUES(9,'named-code','named-code-1','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-8c515b558b384eb0"}','2026-12-23T17:31:09.157996+00:00',NULL);
INSERT INTO "events" VALUES(10,'named-code','named-code-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["report"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-97dca941066b45b3"}','2026-12-23T17:31:09.161717+00:00','step-1-8c515b558b384eb0');
INSERT INTO "events" VALUES(11,'named-code','named-code-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "report", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-d41757fa52dc4af7"}','2026-12-23T17:31:09.165218+00:00','step-2-97dca941066b45b3');
INSERT INTO "events" VALUES(12,'named-code','named-code-1','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "report", "attempt": 1, "audited_step_id": "step-2-97dca941066b45b3", "sha": null, "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-f57ce5366d764bfe"}','2026-12-23T17:31:09.169596+00:00','step-3-d41757fa52dc4af7');
INSERT INTO "events" VALUES(13,'named-code','named-code-1','final_acceptance_applied','awaiting_final_acceptance','stopped','{"decision": "reject", "sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "opened_security_issues": [], "closed_security_issues": [], "next_step_id": null, "stop_kind": "final_rejected", "stop_reason": "Reviewer отклонил миссию при итоговой приёмке."}','2026-12-23T17:31:09.173792+00:00','step-4-f57ce5366d764bfe');
INSERT INTO "events" VALUES(14,'named-code','named-code-2','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-71e89734d7ed4ae9"}','2026-12-23T17:31:09.176363+00:00',NULL);
INSERT INTO "events" VALUES(15,'named-code','named-code-2','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["fix"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-b4d353464e954eac"}','2026-12-23T17:31:09.180408+00:00','step-1-71e89734d7ed4ae9');
INSERT INTO "events" VALUES(16,'named-code','named-code-2','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "fix", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "25edb29f703084e7d76ac8974fc7e005eeb1c93c", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-69d582f50b444d30"}','2026-12-23T17:31:09.184065+00:00','step-2-b4d353464e954eac');
INSERT INTO "events" VALUES(17,'done',NULL,'project_created',NULL,NULL,'{"name": "Проект", "repo_url": "https://example.invalid/fictional-widget-done"}','2026-12-23T17:31:09.186029+00:00',NULL);
INSERT INTO "events" VALUES(18,'done','done-1','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-16db8de13eda483b"}','2026-12-23T17:31:09.187865+00:00',NULL);
INSERT INTO "events" VALUES(19,'done','done-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["code"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-f9133586d1ba413c"}','2026-12-23T17:31:09.191398+00:00','step-1-16db8de13eda483b');
INSERT INTO "events" VALUES(20,'done','done-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "code", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "cb32bd945daf80dbb61ea710e5ac1ccdd0454d9a", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-b28ae6c242e94a3b"}','2026-12-23T17:31:09.194988+00:00','step-2-f9133586d1ba413c');
INSERT INTO "events" VALUES(21,'done','done-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "code", "attempt": 1, "audited_step_id": "step-2-f9133586d1ba413c", "sha": "cb32bd945daf80dbb61ea710e5ac1ccdd0454d9a", "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-b30de78e8eac4ea6"}','2026-12-23T17:31:09.198949+00:00','step-3-b28ae6c242e94a3b');
INSERT INTO "events" VALUES(22,'done',NULL,'issue_type_set',NULL,NULL,'{"issue": "sec-1", "concerns": "code", "previous": "unclear", "reason": "Токен из app.py"}','2026-12-23T17:31:09.201198+00:00',NULL);
INSERT INTO "events" VALUES(23,'done','done-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "code", "attempt": 2, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "58eb1926af4f8b488857cb7901a34010edfc7e61", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-5-97393ed6648d4423"}','2026-12-23T17:31:09.204998+00:00','step-4-b30de78e8eac4ea6');
INSERT INTO "events" VALUES(24,'done','done-1','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "code", "attempt": 2, "audited_step_id": "step-4-b30de78e8eac4ea6", "sha": "58eb1926af4f8b488857cb7901a34010edfc7e61", "opened_security_issues": [], "closed_security_issues": ["sec-1"], "next_step_id": "step-6-f3340f1b44434697"}','2026-12-23T17:31:09.209319+00:00','step-5-97393ed6648d4423');
INSERT INTO "events" VALUES(25,'done','done-1','final_acceptance_applied','awaiting_final_acceptance','completed','{"decision": "accept", "sha": "58eb1926af4f8b488857cb7901a34010edfc7e61", "opened_security_issues": [], "closed_security_issues": [], "next_step_id": null}','2026-12-23T17:31:09.213205+00:00','step-6-f3340f1b44434697');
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
INSERT INTO "missions" VALUES('named-text-1','named-text','Добавить приветствие','[{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','active','awaiting_final_acceptance',0,2,0,'2026-12-23T17:31:09.138827+00:00','2026-12-23T17:31:09.154241+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
INSERT INTO "missions" VALUES('named-code-1','named-code','Добавить приветствие','[{"id": "report", "title": "Карточка report", "description": "Описание report", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','stopped','stopped',0,1,0,'2026-12-23T17:31:09.157704+00:00','2026-12-23T17:31:09.173692+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,'final_rejected','Reviewer отклонил миссию при итоговой приёмке.');
INSERT INTO "missions" VALUES('named-code-2','named-code','Добавить приветствие','[{"id": "fix", "title": "Карточка fix", "description": "Описание fix", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]','active','awaiting_auditor',0,1,0,'2026-12-23T17:31:09.176077+00:00','2026-12-23T17:31:09.183833+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
INSERT INTO "missions" VALUES('done-1','done','Добавить приветствие','[{"id": "code", "title": "Карточка code", "description": "Описание code", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]','completed','completed',0,2,0,'2026-12-23T17:31:09.187534+00:00','2026-12-23T17:31:09.213128+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        repo_url TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
INSERT INTO "projects" VALUES('named-text','Проект','https://example.invalid/fictional-widget-named-text','2026-12-23T17:31:09.136935+00:00');
INSERT INTO "projects" VALUES('named-code','Проект','https://example.invalid/fictional-widget-named-code','2026-12-23T17:31:09.155986+00:00');
INSERT INTO "projects" VALUES('done','Проект','https://example.invalid/fictional-widget-done','2026-12-23T17:31:09.185923+00:00');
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
INSERT INTO "security_issues" VALUES('named-text',1,'named-text-1','report','app.py, строка 10: eval от ввода','closed','step-3-370e2d15ba714b4e',NULL,'2026-12-23T17:31:09.147742+00:00','step-5-d88a83bc82cd408e',NULL,'Проверено запуском','2026-12-23T17:31:09.154189+00:00','text',NULL);
INSERT INTO "security_issues" VALUES('named-code',1,'named-code-1','report','Ключ сервиса в отчёте','open','step-3-d41757fa52dc4af7',NULL,'2026-12-23T17:31:09.169092+00:00',NULL,NULL,NULL,NULL,'code',NULL);
INSERT INTO "security_issues" VALUES('done',1,'done-1','code','Токен в app.py','closed','step-3-b28ae6c242e94a3b','cb32bd945daf80dbb61ea710e5ac1ccdd0454d9a','2026-12-23T17:31:09.198608+00:00','step-5-97393ed6648d4423','58eb1926af4f8b488857cb7901a34010edfc7e61','Проверено запуском','2026-12-23T17:31:09.209000+00:00','code','Токен из app.py');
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
INSERT INTO "steps" VALUES('step-1-dcb72784dd2941dd','named-text','named-text-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T17:31:09.138974+00:00','2026-12-23T17:31:09.141842+00:00');
INSERT INTO "steps" VALUES('step-2-0887c20305804547','named-text','named-text-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T17:31:09.142019+00:00','2026-12-23T17:31:09.144559+00:00');
INSERT INTO "steps" VALUES('step-3-370e2d15ba714b4e','named-text','named-text-1',3,'awaiting_auditor',0,1,'step-2-0887c20305804547','answered','2026-12-23T17:31:09.144746+00:00','2026-12-23T17:31:09.147658+00:00');
INSERT INTO "steps" VALUES('step-4-f784c28910e646ae','named-text','named-text-1',4,'awaiting_executor',0,2,NULL,'answered','2026-12-23T17:31:09.147894+00:00','2026-12-23T17:31:09.150816+00:00');
INSERT INTO "steps" VALUES('step-5-d88a83bc82cd408e','named-text','named-text-1',5,'awaiting_auditor',0,2,'step-4-f784c28910e646ae','answered','2026-12-23T17:31:09.150961+00:00','2026-12-23T17:31:09.154131+00:00');
INSERT INTO "steps" VALUES('step-6-ed39065911f34f96','named-text','named-text-1',6,'awaiting_final_acceptance',NULL,NULL,NULL,'open','2026-12-23T17:31:09.154324+00:00',NULL);
INSERT INTO "steps" VALUES('step-1-8c515b558b384eb0','named-code','named-code-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T17:31:09.157821+00:00','2026-12-23T17:31:09.161283+00:00');
INSERT INTO "steps" VALUES('step-2-97dca941066b45b3','named-code','named-code-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T17:31:09.161591+00:00','2026-12-23T17:31:09.164907+00:00');
INSERT INTO "steps" VALUES('step-3-d41757fa52dc4af7','named-code','named-code-1',3,'awaiting_auditor',0,1,'step-2-97dca941066b45b3','answered','2026-12-23T17:31:09.165115+00:00','2026-12-23T17:31:09.168980+00:00');
INSERT INTO "steps" VALUES('step-4-f57ce5366d764bfe','named-code','named-code-1',4,'awaiting_final_acceptance',NULL,NULL,NULL,'answered','2026-12-23T17:31:09.169415+00:00','2026-12-23T17:31:09.173594+00:00');
INSERT INTO "steps" VALUES('step-1-71e89734d7ed4ae9','named-code','named-code-2',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T17:31:09.176242+00:00','2026-12-23T17:31:09.180081+00:00');
INSERT INTO "steps" VALUES('step-2-b4d353464e954eac','named-code','named-code-2',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T17:31:09.180302+00:00','2026-12-23T17:31:09.183750+00:00');
INSERT INTO "steps" VALUES('step-3-69d582f50b444d30','named-code','named-code-2',3,'awaiting_auditor',0,1,'step-2-b4d353464e954eac','open','2026-12-23T17:31:09.183952+00:00',NULL);
INSERT INTO "steps" VALUES('step-1-16db8de13eda483b','done','done-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-23T17:31:09.187741+00:00','2026-12-23T17:31:09.191081+00:00');
INSERT INTO "steps" VALUES('step-2-f9133586d1ba413c','done','done-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-23T17:31:09.191300+00:00','2026-12-23T17:31:09.194677+00:00');
INSERT INTO "steps" VALUES('step-3-b28ae6c242e94a3b','done','done-1',3,'awaiting_auditor',0,1,'step-2-f9133586d1ba413c','answered','2026-12-23T17:31:09.194888+00:00','2026-12-23T17:31:09.198467+00:00');
INSERT INTO "steps" VALUES('step-4-b30de78e8eac4ea6','done','done-1',4,'awaiting_executor',0,2,NULL,'answered','2026-12-23T17:31:09.198836+00:00','2026-12-23T17:31:09.204655+00:00');
INSERT INTO "steps" VALUES('step-5-97393ed6648d4423','done','done-1',5,'awaiting_auditor',0,2,'step-4-b30de78e8eac4ea6','answered','2026-12-23T17:31:09.204888+00:00','2026-12-23T17:31:09.208917+00:00');
INSERT INTO "steps" VALUES('step-6-f3340f1b44434697','done','done-1',6,'awaiting_final_acceptance',NULL,NULL,NULL,'answered','2026-12-23T17:31:09.209201+00:00','2026-12-23T17:31:09.213044+00:00');
CREATE UNIQUE INDEX one_active_mission ON missions(project_id) WHERE status = 'active';
CREATE UNIQUE INDEX one_open_step ON steps(mission_id) WHERE status = 'open';
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',25);
COMMIT;
-- Метки в заголовке файла iterdump() не сохраняет.
PRAGMA application_id = 1095913298;
PRAGMA user_version = 3;
