-- Дамп базы, созданной кодом версии 0.2.1 (коммит e609573). Данные вымышленные.
BEGIN TRANSACTION;
CREATE TABLE answers (
        step_id TEXT PRIMARY KEY REFERENCES steps(id),
        fingerprint TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
INSERT INTO "answers" VALUES('step-1-df21c064d63f4e3b','817103a5e9a76b3a7bf58c7c95db864537ee6d342c68791dd7e6a21b99370d26','{"type": "mission_proposal", "project_id": "open", "mission_id": "open-1", "step_id": "step-1-df21c064d63f4e3b", "goal": "Добавить приветствие", "cards": [{"id": "card-1", "title": "Карточка card-1", "description": "Описание card-1", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]}','2026-12-22T20:40:50.734074+00:00');
INSERT INTO "answers" VALUES('step-2-263dc37ab7ab439c','3aaa34b2c96bc52f53fdff97d2dfe088d2141612feabd94f53c1395279c38fe9','{"type": "executor_result", "project_id": "open", "mission_id": "open-1", "step_id": "step-2-263dc37ab7ab439c", "card_id": "card-1", "attempt": 1, "summary": "Готово", "files_changed": ["widget.py"], "sha": "1a288a1df926f3f6233acf9a27c093255069ef9a", "branch": "work", "pushed": true}','2026-12-22T20:40:50.736437+00:00');
INSERT INTO "answers" VALUES('step-3-0c4f934a7fd4427e','fe03ea6ad4fbba9b64862fae31e0dd46366b723334e441539d0ac1944a3daae8','{"type": "auditor_result", "project_id": "open", "mission_id": "open-1", "step_id": "step-3-0c4f934a7fd4427e", "card_id": "card-1", "attempt": 1, "sha": "1a288a1df926f3f6233acf9a27c093255069ef9a", "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Нет теста"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": ["Токен в app.py"], "resolved_security_issues": []}','2026-12-22T20:40:50.739124+00:00');
INSERT INTO "answers" VALUES('step-1-d34895d874164458','6e7763af655bde04be69becb226ed0097dcae26650a15bae42a64c4905c047ab','{"type": "mission_proposal", "project_id": "open", "mission_id": "open-2", "step_id": "step-1-d34895d874164458", "goal": "Добавить приветствие", "cards": [{"id": "text", "title": "Карточка text", "description": "Описание text", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-22T20:40:50.747851+00:00');
INSERT INTO "answers" VALUES('step-2-d91b5d9d98e146e5','8ff2df187013a4eb559cfe3b237912df243263e74c4379ad68ef5bf9b1c70044','{"type": "executor_result", "project_id": "open", "mission_id": "open-2", "step_id": "step-2-d91b5d9d98e146e5", "card_id": "text", "attempt": 1, "summary": "Готово", "files_changed": [], "result_text": "Текст результата"}','2026-12-22T20:40:50.751848+00:00');
INSERT INTO "answers" VALUES('step-1-db3db45409a7434b','811f0533793a2c500c2188425f1dca951073c21c4063b1cd4eeb7eb2c8fa6390','{"type": "mission_proposal", "project_id": "formal", "mission_id": "formal-1", "step_id": "step-1-db3db45409a7434b", "goal": "Добавить приветствие", "cards": [{"id": "card-1", "title": "Карточка card-1", "description": "Описание card-1", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]}','2026-12-22T20:40:50.759300+00:00');
INSERT INTO "answers" VALUES('step-2-3d7f4cfec3774aab','0ef1d087f91771eeb23aa67496d8b813a6c2137c05ca6d1add0e28cbd755a2e4','{"type": "executor_result", "project_id": "formal", "mission_id": "formal-1", "step_id": "step-2-3d7f4cfec3774aab", "card_id": "card-1", "attempt": 1, "summary": "Готово", "files_changed": ["widget.py"], "sha": "91577c786d6246cf31a8ec663a731cc28dc036da", "branch": "work", "pushed": true}','2026-12-22T20:40:50.763159+00:00');
INSERT INTO "answers" VALUES('step-3-3cd183f221b04d4e','cec1790181e7f78aa794c9ce1b3ac8c58f5310e0c26f69342d55f6da1b4faa9e','{"type": "auditor_result", "project_id": "formal", "mission_id": "formal-1", "step_id": "step-3-3cd183f221b04d4e", "card_id": "card-1", "attempt": 1, "sha": "91577c786d6246cf31a8ec663a731cc28dc036da", "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Нет теста"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": ["Токен в app.py"], "resolved_security_issues": []}','2026-12-22T20:40:50.767217+00:00');
INSERT INTO "answers" VALUES('step-1-462647a62fd5443c','f2dc7eb0a325bdb82b967e6d04fafa51cf2a49e44885b4f69b5b6f58d7490a43','{"type": "mission_proposal", "project_id": "formal", "mission_id": "formal-2", "step_id": "step-1-462647a62fd5443c", "goal": "Добавить приветствие", "cards": [{"id": "text", "title": "Карточка text", "description": "Описание text", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-22T20:40:50.777046+00:00');
INSERT INTO "answers" VALUES('step-2-3d8a86384a51495b','4c4401c80f07452484d872ae74c97bf136cdf379a3b3e8964f725c93308fd929','{"type": "executor_result", "project_id": "formal", "mission_id": "formal-2", "step_id": "step-2-3d8a86384a51495b", "card_id": "text", "attempt": 1, "summary": "Готово", "files_changed": [], "result_text": "Текст результата"}','2026-12-22T20:40:50.780932+00:00');
INSERT INTO "answers" VALUES('step-3-3131e4db621742dc','4a94d849a86ebabac9e6fa86ed0aa1ea2f87e4cd216f670b014f8ca9f92369b3','{"type": "auditor_result", "project_id": "formal", "mission_id": "formal-2", "step_id": "step-3-3131e4db621742dc", "card_id": "text", "attempt": 1, "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": [], "resolved_security_issues": [{"id": "sec-1", "basis": "Проверено запуском"}]}','2026-12-22T20:40:50.784567+00:00');
INSERT INTO "answers" VALUES('step-1-fe069b5df2114b53','93200f1ba00da912d581da338255b4473d9390189d07d29fbff34c889dc1fce1','{"type": "mission_proposal", "project_id": "mixed", "mission_id": "mixed-1", "step_id": "step-1-fe069b5df2114b53", "goal": "Добавить приветствие", "cards": [{"id": "text", "title": "Карточка text", "description": "Описание text", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]}','2026-12-22T20:40:50.793613+00:00');
INSERT INTO "answers" VALUES('step-2-0da32d567d264716','6b506383d972e48cbe146e79c65f475b45fdbb4916f4a794acedf18d0b3d16e4','{"type": "executor_result", "project_id": "mixed", "mission_id": "mixed-1", "step_id": "step-2-0da32d567d264716", "card_id": "text", "attempt": 1, "summary": "Объяснение исполнителя", "files_changed": [], "result_text": "Токен abc"}','2026-12-22T20:40:50.797519+00:00');
INSERT INTO "answers" VALUES('step-3-651c35ff1b5445cf','11147fbe359391b28653265bdcca4bf2375e1825c713779273ecd41d1a4d80f4','{"type": "auditor_result", "project_id": "mixed", "mission_id": "mixed-1", "step_id": "step-3-651c35ff1b5445cf", "card_id": "text", "attempt": 1, "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Нет теста"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": ["Секрет в тексте"], "resolved_security_issues": []}','2026-12-22T20:40:50.801112+00:00');
INSERT INTO "answers" VALUES('step-4-65f58f701abd4fe7','3e45b9896813820e8f942376ee96bcd91ec1beb8390d4e53b61df67da4be62a1','{"type": "executor_result", "project_id": "mixed", "mission_id": "mixed-1", "step_id": "step-4-65f58f701abd4fe7", "card_id": "text", "attempt": 2, "summary": "Готово", "files_changed": [], "result_text": "Текст результата"}','2026-12-22T20:40:50.813660+00:00');
INSERT INTO "answers" VALUES('step-5-8e0edc7cf2a64432','a90d74027f4c25923e2e3ba4d3361e566f30a1280a39b569e4f91d16d521e4c6','{"type": "auditor_result", "project_id": "mixed", "mission_id": "mixed-1", "step_id": "step-5-8e0edc7cf2a64432", "card_id": "text", "attempt": 2, "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [{"id": "remark-1", "basis": "Проверено запуском"}], "clarification_question": null, "critical_security_issues": [], "resolved_security_issues": [{"id": "sec-1", "basis": "Проверено запуском"}]}','2026-12-22T20:40:50.818093+00:00');
INSERT INTO "answers" VALUES('step-6-4c26036e3c9f4fa6','e439a6a5987b1ca8f65d1a485a778ec59c07377a30e8ca59b039a6ba0d688933','{"type": "final_acceptance", "project_id": "mixed", "mission_id": "mixed-1", "step_id": "step-6-4c26036e3c9f4fa6", "decision": "reject", "card_reviews": [{"card_id": "text", "result": "confirmed", "basis": "Проверил diff"}], "remarks": [], "critical_security_issues": ["Пароль в config.py"]}','2026-12-22T20:40:50.822563+00:00');
INSERT INTO "answers" VALUES('step-1-14b3fb2d968c4a59','62ca8bfcde467734fb369fd908f834e4c9572831f916ebf2bc051516a0366e3a','{"type": "mission_proposal", "project_id": "mixed", "mission_id": "mixed-2", "step_id": "step-1-14b3fb2d968c4a59", "goal": "Добавить приветствие", "cards": [{"id": "card-1", "title": "Карточка card-1", "description": "Описание card-1", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]}','2026-12-22T20:40:50.830527+00:00');
INSERT INTO "answers" VALUES('step-2-fe68eff9f32b4ee5','7090464c4c39efc6bc1c7b3119398b0bcb125622ab73a2c5c0e7605c060127d9','{"type": "executor_result", "project_id": "mixed", "mission_id": "mixed-2", "step_id": "step-2-fe68eff9f32b4ee5", "card_id": "card-1", "attempt": 1, "summary": "Готово", "files_changed": ["widget.py"], "sha": "c599a26bb295ea51027c39f64c24b5d152116589", "branch": "work", "pushed": true}','2026-12-22T20:40:50.834599+00:00');
INSERT INTO "answers" VALUES('step-3-7794168d55ec44af','93960dc566a1f0414e855e618cb871fa2089c4d16e946bba1d2e2ee6f4cd8b28','{"type": "auditor_result", "project_id": "mixed", "mission_id": "mixed-2", "step_id": "step-3-7794168d55ec44af", "card_id": "card-1", "attempt": 1, "sha": "c599a26bb295ea51027c39f64c24b5d152116589", "verdict": "rework", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": ["Нет теста"], "resolved_remarks": [], "clarification_question": null, "critical_security_issues": ["Токен в логе"], "resolved_security_issues": []}','2026-12-22T20:40:50.839193+00:00');
INSERT INTO "answers" VALUES('step-4-c79245bc2fa646ec','f9684addaaa8091cddce20a6a851040a6557eb05ab398da51e746cddc396a5d4','{"type": "executor_result", "project_id": "mixed", "mission_id": "mixed-2", "step_id": "step-4-c79245bc2fa646ec", "card_id": "card-1", "attempt": 2, "summary": "Готово", "files_changed": ["widget.py"], "sha": "98fa975ced1ee44efc076502b149f777326d85b9", "branch": "work", "pushed": true}','2026-12-22T20:40:50.843318+00:00');
INSERT INTO "answers" VALUES('step-5-b377f1dace464f8d','f4a78e5cc7415e5912b0e6341b3659582d6937c88ece476b8fb2df7836b5d045','{"type": "auditor_result", "project_id": "mixed", "mission_id": "mixed-2", "step_id": "step-5-b377f1dace464f8d", "card_id": "card-1", "attempt": 2, "sha": "98fa975ced1ee44efc076502b149f777326d85b9", "verdict": "pass", "criteria_results": [{"criterion": 1, "result": "met", "basis": "Тесты прошли"}], "remarks": [], "resolved_remarks": [{"id": "remark-1", "basis": "Проверено запуском"}], "clarification_question": null, "critical_security_issues": [], "resolved_security_issues": [{"id": "sec-2", "basis": "Проверено запуском"}, {"id": "sec-3", "basis": "Проверено запуском"}]}','2026-12-22T20:40:50.847847+00:00');
INSERT INTO "answers" VALUES('step-6-ace2714f085e4bbe','da9f5747a1d34b5244418382f9fd022d17149cfb75e1196c92a0092352b2de1e','{"type": "final_acceptance", "project_id": "mixed", "mission_id": "mixed-2", "step_id": "step-6-ace2714f085e4bbe", "decision": "accept", "card_reviews": [{"card_id": "card-1", "result": "confirmed", "basis": "Проверил diff"}], "remarks": [], "critical_security_issues": []}','2026-12-22T20:40:50.852539+00:00');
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
INSERT INTO "events" VALUES(1,'open',NULL,'project_created',NULL,NULL,'{"name": "Проект", "repo_url": "https://example.invalid/fictional-widget-open"}','2026-12-22T20:40:50.729544+00:00',NULL);
INSERT INTO "events" VALUES(2,'open','open-1','mission_started',NULL,'mission_proposal','{"goal": "Исправить", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-df21c064d63f4e3b"}','2026-12-22T20:40:50.731482+00:00',NULL);
INSERT INTO "events" VALUES(3,'open','open-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["card-1"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-263dc37ab7ab439c"}','2026-12-22T20:40:50.734328+00:00','step-1-df21c064d63f4e3b');
INSERT INTO "events" VALUES(4,'open','open-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "1a288a1df926f3f6233acf9a27c093255069ef9a", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-0c4f934a7fd4427e"}','2026-12-22T20:40:50.736645+00:00','step-2-263dc37ab7ab439c');
INSERT INTO "events" VALUES(5,'open','open-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "card-1", "attempt": 1, "audited_step_id": "step-2-263dc37ab7ab439c", "sha": "1a288a1df926f3f6233acf9a27c093255069ef9a", "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-a889cf6ffd3e46e1"}','2026-12-22T20:40:50.739397+00:00','step-3-0c4f934a7fd4427e');
INSERT INTO "events" VALUES(6,'open','open-1','stopped_by_owner','awaiting_executor','stopped','{"reason": "Меняем план", "cancelled_step_id": "step-4-a889cf6ffd3e46e1"}','2026-12-22T20:40:50.741544+00:00',NULL);
INSERT INTO "events" VALUES(7,'open','open-2','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-d34895d874164458"}','2026-12-22T20:40:50.744073+00:00',NULL);
INSERT INTO "events" VALUES(8,'open','open-2','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["text"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-d91b5d9d98e146e5"}','2026-12-22T20:40:50.748278+00:00','step-1-d34895d874164458');
INSERT INTO "events" VALUES(9,'open','open-2','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "text", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-30f8c3dc957745cd"}','2026-12-22T20:40:50.752315+00:00','step-2-d91b5d9d98e146e5');
INSERT INTO "events" VALUES(10,'formal',NULL,'project_created',NULL,NULL,'{"name": "Проект", "repo_url": "https://example.invalid/fictional-widget-formal"}','2026-12-22T20:40:50.754175+00:00',NULL);
INSERT INTO "events" VALUES(11,'formal','formal-1','mission_started',NULL,'mission_proposal','{"goal": "Исправить", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-db3db45409a7434b"}','2026-12-22T20:40:50.756066+00:00',NULL);
INSERT INTO "events" VALUES(12,'formal','formal-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["card-1"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-3d7f4cfec3774aab"}','2026-12-22T20:40:50.759633+00:00','step-1-db3db45409a7434b');
INSERT INTO "events" VALUES(13,'formal','formal-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "91577c786d6246cf31a8ec663a731cc28dc036da", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-3cd183f221b04d4e"}','2026-12-22T20:40:50.763540+00:00','step-2-3d7f4cfec3774aab');
INSERT INTO "events" VALUES(14,'formal','formal-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "card-1", "attempt": 1, "audited_step_id": "step-2-3d7f4cfec3774aab", "sha": "91577c786d6246cf31a8ec663a731cc28dc036da", "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-c8d42f2fb7ff4e44"}','2026-12-22T20:40:50.767673+00:00','step-3-3cd183f221b04d4e');
INSERT INTO "events" VALUES(15,'formal','formal-1','stopped_by_owner','awaiting_executor','stopped','{"reason": "Меняем план", "cancelled_step_id": "step-4-c8d42f2fb7ff4e44"}','2026-12-22T20:40:50.770387+00:00',NULL);
INSERT INTO "events" VALUES(16,'formal','formal-2','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-462647a62fd5443c"}','2026-12-22T20:40:50.773649+00:00',NULL);
INSERT INTO "events" VALUES(17,'formal','formal-2','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["text"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-3d8a86384a51495b"}','2026-12-22T20:40:50.777371+00:00','step-1-462647a62fd5443c');
INSERT INTO "events" VALUES(18,'formal','formal-2','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "text", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-3131e4db621742dc"}','2026-12-22T20:40:50.781229+00:00','step-2-3d8a86384a51495b');
INSERT INTO "events" VALUES(19,'formal','formal-2','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "text", "attempt": 1, "audited_step_id": "step-2-3d8a86384a51495b", "sha": null, "opened_security_issues": [], "closed_security_issues": ["sec-1"], "next_step_id": "step-4-fdf6044c4b314023"}','2026-12-22T20:40:50.785271+00:00','step-3-3131e4db621742dc');
INSERT INTO "events" VALUES(20,'mixed',NULL,'project_created',NULL,NULL,'{"name": "Проект", "repo_url": "https://example.invalid/fictional-widget-mixed"}','2026-12-22T20:40:50.787868+00:00',NULL);
INSERT INTO "events" VALUES(21,'mixed','mixed-1','mission_started',NULL,'mission_proposal','{"goal": "Описать", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-fe069b5df2114b53"}','2026-12-22T20:40:50.790308+00:00',NULL);
INSERT INTO "events" VALUES(22,'mixed','mixed-1','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["text"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-0da32d567d264716"}','2026-12-22T20:40:50.794251+00:00','step-1-fe069b5df2114b53');
INSERT INTO "events" VALUES(23,'mixed','mixed-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "text", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-651c35ff1b5445cf"}','2026-12-22T20:40:50.797979+00:00','step-2-0da32d567d264716');
INSERT INTO "events" VALUES(24,'mixed','mixed-1','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "text", "attempt": 1, "audited_step_id": "step-2-0da32d567d264716", "sha": null, "opened_security_issues": ["sec-1"], "closed_security_issues": [], "next_step_id": "step-4-65f58f701abd4fe7"}','2026-12-22T20:40:50.801509+00:00','step-3-651c35ff1b5445cf');
INSERT INTO "events" VALUES(25,'mixed','mixed-1','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "text", "attempt": 2, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": null, "branch": null, "pushed": null, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-5-8e0edc7cf2a64432"}','2026-12-22T20:40:50.814124+00:00','step-4-65f58f701abd4fe7');
INSERT INTO "events" VALUES(26,'mixed','mixed-1','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "text", "attempt": 2, "audited_step_id": "step-4-65f58f701abd4fe7", "sha": null, "opened_security_issues": [], "closed_security_issues": ["sec-1"], "next_step_id": "step-6-4c26036e3c9f4fa6"}','2026-12-22T20:40:50.818837+00:00','step-5-8e0edc7cf2a64432');
INSERT INTO "events" VALUES(27,'mixed','mixed-1','final_acceptance_applied','awaiting_final_acceptance','stopped','{"decision": "reject", "sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "opened_security_issues": ["sec-2"], "closed_security_issues": [], "next_step_id": null, "stop_kind": "final_rejected", "stop_reason": "Reviewer отклонил миссию при итоговой приёмке."}','2026-12-22T20:40:50.823109+00:00','step-6-4c26036e3c9f4fa6');
INSERT INTO "events" VALUES(28,'mixed','mixed-2','mission_started',NULL,'mission_proposal','{"goal": "Исправить", "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "next_step_id": "step-1-14b3fb2d968c4a59"}','2026-12-22T20:40:50.826320+00:00',NULL);
INSERT INTO "events" VALUES(29,'mixed','mixed-2','mission_proposal_applied','mission_proposal','awaiting_executor','{"goal": "Добавить приветствие", "cards": ["card-1"], "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-2-fe68eff9f32b4ee5"}','2026-12-22T20:40:50.831023+00:00','step-1-14b3fb2d968c4a59');
INSERT INTO "events" VALUES(30,'mixed','mixed-2','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 1, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "c599a26bb295ea51027c39f64c24b5d152116589", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-3-7794168d55ec44af"}','2026-12-22T20:40:50.835188+00:00','step-2-fe68eff9f32b4ee5');
INSERT INTO "events" VALUES(31,'mixed','mixed-2','auditor_rework','awaiting_auditor','awaiting_executor','{"card_id": "card-1", "attempt": 1, "audited_step_id": "step-2-fe68eff9f32b4ee5", "sha": "c599a26bb295ea51027c39f64c24b5d152116589", "opened_security_issues": ["sec-3"], "closed_security_issues": [], "next_step_id": "step-4-c79245bc2fa646ec"}','2026-12-22T20:40:50.839631+00:00','step-3-7794168d55ec44af');
INSERT INTO "events" VALUES(32,'mixed','mixed-2','executor_result_applied','awaiting_executor','awaiting_auditor','{"card_id": "card-1", "attempt": 2, "base_sha": "b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0", "sha": "98fa975ced1ee44efc076502b149f777326d85b9", "branch": "work", "pushed": true, "opened_security_issues": [], "closed_security_issues": [], "next_step_id": "step-5-b377f1dace464f8d"}','2026-12-22T20:40:50.843676+00:00','step-4-c79245bc2fa646ec');
INSERT INTO "events" VALUES(33,'mixed','mixed-2','auditor_pass','awaiting_auditor','awaiting_final_acceptance','{"card_id": "card-1", "attempt": 2, "audited_step_id": "step-4-c79245bc2fa646ec", "sha": "98fa975ced1ee44efc076502b149f777326d85b9", "opened_security_issues": [], "closed_security_issues": ["sec-2", "sec-3"], "next_step_id": "step-6-ace2714f085e4bbe"}','2026-12-22T20:40:50.848202+00:00','step-5-b377f1dace464f8d');
INSERT INTO "events" VALUES(34,'mixed','mixed-2','final_acceptance_applied','awaiting_final_acceptance','completed','{"decision": "accept", "sha": "98fa975ced1ee44efc076502b149f777326d85b9", "opened_security_issues": [], "closed_security_issues": [], "next_step_id": null}','2026-12-22T20:40:50.852871+00:00','step-6-ace2714f085e4bbe');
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
INSERT INTO "missions" VALUES('open-1','open','Добавить приветствие','[{"id": "card-1", "title": "Карточка card-1", "description": "Описание card-1", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]','stopped','stopped',0,2,0,'2026-12-22T20:40:50.731237+00:00','2026-12-22T20:40:50.741500+00:00','Исправить','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,'owner','Меняем план');
INSERT INTO "missions" VALUES('open-2','open','Добавить приветствие','[{"id": "text", "title": "Карточка text", "description": "Описание text", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','active','awaiting_auditor',0,1,0,'2026-12-22T20:40:50.743679+00:00','2026-12-22T20:40:50.752061+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
INSERT INTO "missions" VALUES('formal-1','formal','Добавить приветствие','[{"id": "card-1", "title": "Карточка card-1", "description": "Описание card-1", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]','stopped','stopped',0,2,0,'2026-12-22T20:40:50.755683+00:00','2026-12-22T20:40:50.770276+00:00','Исправить','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,'owner','Меняем план');
INSERT INTO "missions" VALUES('formal-2','formal','Добавить приветствие','[{"id": "text", "title": "Карточка text", "description": "Описание text", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','active','awaiting_final_acceptance',0,1,0,'2026-12-22T20:40:50.773371+00:00','2026-12-22T20:40:50.784924+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
INSERT INTO "missions" VALUES('mixed-1','mixed','Добавить приветствие','[{"id": "text", "title": "Карточка text", "description": "Описание text", "criteria": ["greet() возвращает «Привет»"], "code_change": false}]','stopped','stopped',0,2,0,'2026-12-22T20:40:50.790002+00:00','2026-12-22T20:40:50.823030+00:00','Описать','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,'final_rejected','Reviewer отклонил миссию при итоговой приёмке.');
INSERT INTO "missions" VALUES('mixed-2','mixed','Добавить приветствие','[{"id": "card-1", "title": "Карточка card-1", "description": "Описание card-1", "criteria": ["greet() возвращает «Привет»"], "code_change": true}]','completed','completed',0,2,0,'2026-12-22T20:40:50.826024+00:00','2026-12-22T20:40:50.852804+00:00','Исправить','b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0',0,NULL,NULL);
CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        repo_url TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
INSERT INTO "projects" VALUES('open','Проект','https://example.invalid/fictional-widget-open','2026-12-22T20:40:50.729434+00:00');
INSERT INTO "projects" VALUES('formal','Проект','https://example.invalid/fictional-widget-formal','2026-12-22T20:40:50.754080+00:00');
INSERT INTO "projects" VALUES('mixed','Проект','https://example.invalid/fictional-widget-mixed','2026-12-22T20:40:50.787676+00:00');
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
        closed_at TEXT,
        PRIMARY KEY (project_id, number),
        CHECK ((status = 'closed') = (closed_step_id IS NOT NULL AND closed_basis IS NOT NULL))
    );
INSERT INTO "security_issues" VALUES('open',1,'open-1','card-1','Токен в app.py','open','step-3-0c4f934a7fd4427e','1a288a1df926f3f6233acf9a27c093255069ef9a','2026-12-22T20:40:50.739249+00:00',NULL,NULL,NULL,NULL);
INSERT INTO "security_issues" VALUES('formal',1,'formal-1','card-1','Токен в app.py','closed','step-3-3cd183f221b04d4e','91577c786d6246cf31a8ec663a731cc28dc036da','2026-12-22T20:40:50.767435+00:00','step-3-3131e4db621742dc',NULL,'Проверено запуском','2026-12-22T20:40:50.784848+00:00');
INSERT INTO "security_issues" VALUES('mixed',1,'mixed-1','text','Секрет в тексте','closed','step-3-651c35ff1b5445cf',NULL,'2026-12-22T20:40:50.801279+00:00','step-5-8e0edc7cf2a64432',NULL,'Проверено запуском','2026-12-22T20:40:50.818283+00:00');
INSERT INTO "security_issues" VALUES('mixed',2,'mixed-1',NULL,'Пароль в config.py','closed','step-6-4c26036e3c9f4fa6',NULL,'2026-12-22T20:40:50.822955+00:00','step-5-b377f1dace464f8d','98fa975ced1ee44efc076502b149f777326d85b9','Проверено запуском','2026-12-22T20:40:50.848014+00:00');
INSERT INTO "security_issues" VALUES('mixed',3,'mixed-2','card-1','Токен в логе','closed','step-3-7794168d55ec44af','c599a26bb295ea51027c39f64c24b5d152116589','2026-12-22T20:40:50.839402+00:00','step-5-b377f1dace464f8d','98fa975ced1ee44efc076502b149f777326d85b9','Проверено запуском','2026-12-22T20:40:50.848049+00:00');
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
INSERT INTO "steps" VALUES('step-1-df21c064d63f4e3b','open','open-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.731368+00:00','2026-12-22T20:40:50.734147+00:00');
INSERT INTO "steps" VALUES('step-2-263dc37ab7ab439c','open','open-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-22T20:40:50.734275+00:00','2026-12-22T20:40:50.736503+00:00');
INSERT INTO "steps" VALUES('step-3-0c4f934a7fd4427e','open','open-1',3,'awaiting_auditor',0,1,'step-2-263dc37ab7ab439c','answered','2026-12-22T20:40:50.736601+00:00','2026-12-22T20:40:50.739197+00:00');
INSERT INTO "steps" VALUES('step-4-a889cf6ffd3e46e1','open','open-1',4,'awaiting_executor',0,2,NULL,'cancelled','2026-12-22T20:40:50.739343+00:00','2026-12-22T20:40:50.741427+00:00');
INSERT INTO "steps" VALUES('step-1-d34895d874164458','open','open-2',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.743943+00:00','2026-12-22T20:40:50.747984+00:00');
INSERT INTO "steps" VALUES('step-2-d91b5d9d98e146e5','open','open-2',2,'awaiting_executor',0,1,NULL,'answered','2026-12-22T20:40:50.748197+00:00','2026-12-22T20:40:50.751974+00:00');
INSERT INTO "steps" VALUES('step-3-30f8c3dc957745cd','open','open-2',3,'awaiting_auditor',0,1,'step-2-d91b5d9d98e146e5','open','2026-12-22T20:40:50.752217+00:00',NULL);
INSERT INTO "steps" VALUES('step-1-db3db45409a7434b','formal','formal-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.755926+00:00','2026-12-22T20:40:50.759398+00:00');
INSERT INTO "steps" VALUES('step-2-3d7f4cfec3774aab','formal','formal-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-22T20:40:50.759568+00:00','2026-12-22T20:40:50.763277+00:00');
INSERT INTO "steps" VALUES('step-3-3cd183f221b04d4e','formal','formal-1',3,'awaiting_auditor',0,1,'step-2-3d7f4cfec3774aab','answered','2026-12-22T20:40:50.763458+00:00','2026-12-22T20:40:50.767338+00:00');
INSERT INTO "steps" VALUES('step-4-c8d42f2fb7ff4e44','formal','formal-1',4,'awaiting_executor',0,2,NULL,'cancelled','2026-12-22T20:40:50.767589+00:00','2026-12-22T20:40:50.770008+00:00');
INSERT INTO "steps" VALUES('step-1-462647a62fd5443c','formal','formal-2',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.773543+00:00','2026-12-22T20:40:50.777156+00:00');
INSERT INTO "steps" VALUES('step-2-3d8a86384a51495b','formal','formal-2',2,'awaiting_executor',0,1,NULL,'answered','2026-12-22T20:40:50.777307+00:00','2026-12-22T20:40:50.781038+00:00');
INSERT INTO "steps" VALUES('step-3-3131e4db621742dc','formal','formal-2',3,'awaiting_auditor',0,1,'step-2-3d8a86384a51495b','answered','2026-12-22T20:40:50.781171+00:00','2026-12-22T20:40:50.784689+00:00');
INSERT INTO "steps" VALUES('step-4-fdf6044c4b314023','formal','formal-2',4,'awaiting_final_acceptance',NULL,NULL,NULL,'open','2026-12-22T20:40:50.785039+00:00',NULL);
INSERT INTO "steps" VALUES('step-1-fe069b5df2114b53','mixed','mixed-1',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.790191+00:00','2026-12-22T20:40:50.793784+00:00');
INSERT INTO "steps" VALUES('step-2-0da32d567d264716','mixed','mixed-1',2,'awaiting_executor',0,1,NULL,'answered','2026-12-22T20:40:50.794159+00:00','2026-12-22T20:40:50.797632+00:00');
INSERT INTO "steps" VALUES('step-3-651c35ff1b5445cf','mixed','mixed-1',3,'awaiting_auditor',0,1,'step-2-0da32d567d264716','answered','2026-12-22T20:40:50.797886+00:00','2026-12-22T20:40:50.801209+00:00');
INSERT INTO "steps" VALUES('step-4-65f58f701abd4fe7','mixed','mixed-1',4,'awaiting_executor',0,2,NULL,'answered','2026-12-22T20:40:50.801426+00:00','2026-12-22T20:40:50.813839+00:00');
INSERT INTO "steps" VALUES('step-5-8e0edc7cf2a64432','mixed','mixed-1',5,'awaiting_auditor',0,2,'step-4-65f58f701abd4fe7','answered','2026-12-22T20:40:50.814038+00:00','2026-12-22T20:40:50.818214+00:00');
INSERT INTO "steps" VALUES('step-6-4c26036e3c9f4fa6','mixed','mixed-1',6,'awaiting_final_acceptance',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.818616+00:00','2026-12-22T20:40:50.822686+00:00');
INSERT INTO "steps" VALUES('step-1-14b3fb2d968c4a59','mixed','mixed-2',1,'mission_proposal',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.826208+00:00','2026-12-22T20:40:50.830656+00:00');
INSERT INTO "steps" VALUES('step-2-fe68eff9f32b4ee5','mixed','mixed-2',2,'awaiting_executor',0,1,NULL,'answered','2026-12-22T20:40:50.830956+00:00','2026-12-22T20:40:50.834774+00:00');
INSERT INTO "steps" VALUES('step-3-7794168d55ec44af','mixed','mixed-2',3,'awaiting_auditor',0,1,'step-2-fe68eff9f32b4ee5','answered','2026-12-22T20:40:50.835095+00:00','2026-12-22T20:40:50.839309+00:00');
INSERT INTO "steps" VALUES('step-4-c79245bc2fa646ec','mixed','mixed-2',4,'awaiting_executor',0,2,NULL,'answered','2026-12-22T20:40:50.839547+00:00','2026-12-22T20:40:50.843434+00:00');
INSERT INTO "steps" VALUES('step-5-b377f1dace464f8d','mixed','mixed-2',5,'awaiting_auditor',0,2,'step-4-c79245bc2fa646ec','answered','2026-12-22T20:40:50.843594+00:00','2026-12-22T20:40:50.847954+00:00');
INSERT INTO "steps" VALUES('step-6-ace2714f085e4bbe','mixed','mixed-2',6,'awaiting_final_acceptance',NULL,NULL,NULL,'answered','2026-12-22T20:40:50.848136+00:00','2026-12-22T20:40:50.852671+00:00');
CREATE UNIQUE INDEX one_active_mission ON missions(project_id) WHERE status = 'active';
CREATE UNIQUE INDEX one_open_step ON steps(mission_id) WHERE status = 'open';
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',34);
COMMIT;
-- Метки в заголовке файла iterdump() не сохраняет.
PRAGMA application_id = 1095913298;
PRAGMA user_version = 2;
