#!/usr/bin/env python3
"""Сверка локальных копий журналов с авторитетными хешами сервера.

Таблица взята из SQL, выполненного на сервере:
  select id, name, length(decode(body,'base64')),
         md5(decode(body,'base64')),
         encode(sha256(decode(body,'base64')),'hex')
  from relay_uploads where id between 18 and 28;

Для каждой локальной копии проверяется:
  1) побайтовое совпадение с телом выгрузки;
  2) совпадение после снятия/добавления BOM и нормализации CRLF->LF;
  3) совпадение «локальная копия + BOM == тело выгрузки» (строгая проверка,
     что содержание идентично серверному, а различие — только в BOM).
"""
import hashlib, pathlib, os

HERE = pathlib.Path(__file__).resolve().parent

# id -> (имя, байт, md5, sha256) — всё посчитано на сервере
AUTH = {
 18: ("c-cycle.txt",      2021, "7ea15a17d0307b13165d9085948228de", "16d1ddeb8321ebcf93f89063663f2678ec1bb13392b58e9672362fe87025a46b"),
 19: ("e-apply.txt",      4237, "05f72ca59d81005e5b25c2836dc808e8", "b274159198a9497b7924feed1175dac1d983e76274003d4de96549e4c68da049"),
 20: ("f-refusals.txt",   1398, "375e47fa6af559e0a23ee50ecf18306a", "5728aa9e6221e9c52b3bc2bef199499a08bb5b6783b9f495190f1304f47eff8c"),
 21: ("g-integrity.txt",   345, "2cfac2aa2050f44779401fc8d4c439f1", "4ca3ac1bf6e89c39ef45ea75d91dbf7adb2c1b5afc1b4ffe30e8f7c9cc4062ae"),
 22: ("win-prompt-1.txt", 3650, "33b6c883fdf0ba01aec994e22c94befb", "aafd61bc833517e994e766abff5aeb95020d5da22dff104220c072b07dba760c"),
 23: ("a-env.txt",         768, "9c0d7458e856ee18265b44e91121397b", "aa91d053a9c0de8b00310848c75153864f834a167c902bd77ce96aded994dbde"),
 24: ("b-g4.txt",         1694, "aef443850ab61c7d0556197dcf4742ad", "0325e837fe4c0db1e93781aa8eb3f0cd72e33383036f6bf2abd67eda71337539"),
 25: ("h-pilot.txt",      3642, "74d27672a5cacb0a8204f4e31c837ff4", "1f8cfa46c4edaa1ed05ab9477ee1ca5d421af9ad0ce352d94047742e0c4ceb50"),
 26: ("i-refusals.txt",    595, "ad914c65e7787ac98c70fa1a6e2bf15c", "05e703abdce6d17679b54481f797b8dfd1e5d078ebc57b9e84d8ed7b5430d18c"),
 27: ("j-final.txt",      4901, "31862f2b2bca2e327dfde559058a8bfc", "126051ce8bae5a0697506413196f81031e885392828122b01303bff16b905329"),
 28: ("k-cleanup.txt",     505, "cbfdbf50b4c5b7716fec03f3e233ec80", "60d3e5ec712dc99d0cc8b23680db4527ff2fdea1cef9956ce7cac29b793165f4"),
}
BOM = b"\xef\xbb\xbf"

def md5(b): return hashlib.md5(b).hexdigest()
def sha(b): return hashlib.sha256(b).hexdigest()

def classify(path: pathlib.Path, uid: int):
    name, nbytes, want_md5, want_sha = AUTH[uid]
    if not path.exists():
        return "НЕТ ФАЙЛА", []
    raw = path.read_bytes()
    notes = []
    if md5(raw) == want_md5 and sha(raw) == want_sha:
        return "СОВПАДАЕТ ПОБАЙТОВО", notes
    notes.append(f"размер {len(raw)} (сервер {nbytes})")
    # вариант: локально без BOM -> добавить BOM
    if len(raw) + 3 == nbytes:
        cand = BOM + raw
        if md5(cand) == want_md5 and sha(cand) == want_sha:
            return "СОВПАДАЕТ ПОСЛЕ ДОБАВЛЕНИЯ BOM", notes
    # вариант: локально с BOM -> снять BOM
    if raw[:3] == BOM:
        cand = raw[3:]
        if md5(cand) == want_md5 and sha(cand) == want_sha:
            return "СОВПАДАЕТ ПОСЛЕ СНЯТИЯ BOM", notes
    # вариант: нормализация CRLF->LF / LF->CRLF
    for cand, tag in ((raw.replace(b"\r\n", b"\n"), "CRLF->LF"),
                      (raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"), "LF->CRLF")):
        for pre in (b"", BOM):
            c = pre + cand
            if md5(c) == want_md5 and sha(c) == want_sha:
                return f"СОВПАДАЕТ ПОСЛЕ {tag}" + (" + BOM" if pre else ""), notes
    # содержательное сравнение после нормализации окончаний строк
    try:
        a = raw.decode("utf-8-sig").replace("\r\n", "\n")
        b = (HERE / "server-auth" / name).read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
        if a == b:
            return "СОДЕРЖАТЕЛЬНО РАВНЫ (различие только в BOM/окончаниях строк)", notes
        # найти расхождения
        import difflib
        diff = [l for l in difflib.unified_diff(a.splitlines(), b.splitlines(), "local", "server", lineterm="")][2:]
        notes.append(f"расхождений по строкам: {max(0,(len(diff)-2)//2)}")
        for l in diff[:6]:
            notes.append("   " + l)
    except Exception as e:
        notes.append(f"(сравнение не выполнено: {e})")
    return "СОДЕРЖАТЕЛЬНО РАЗЛИЧАЕТСЯ", notes

base = HERE
print("=" * 78)
print("СВЕРКА ЛОКАЛЬНЫХ КОПИЙ С АВТОРИТЕТНЫМИ ХЕШАМИ СЕРВЕРА")
print("=" * 78)
for uid in sorted(AUTH):
    name = AUTH[uid][0]
    print(f"\n--- upload {uid}  {name}")
    for label, d in (("server-auth/", base / "server-auth"), ("win-logs/", base / "win-logs")):
        p = d / name
        if not p.exists():
            print(f"    {label:<13} — файла нет")
            continue
        verdict, notes = classify(p, uid)
        print(f"    {label:<13} {verdict}")
        for n in notes:
            print(f"                 {n}")
print()
