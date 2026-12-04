"""Hindsight and answer-model clients for the synthetic, single-pair experiment."""
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

SYSTEM = ("Ты отвечаешь Лине по-русски. Используй только факты из переданного пакета памяти. "
          "Если ответа на часть вопроса в пакете нет, прямо скажи, что об этом сведений нет.")
SUMMARY_QUESTION = "Составь короткую справку по всем представленным сведениям о Лине и её кружке. Сохрани названия и числа."


def http(method, url, body=None, headers=None):
    raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = Request(url, method=method, data=raw, headers={"Content-Type": "application/json", **(headers or {})})
    with urlopen(req, timeout=120) as res:
        return json.load(res)


class Engine:
    def __init__(self, bank_id):
        self.root = os.environ["HINDSIGHT_BANKS_URL"].rstrip("/")
        self.bank = self.root + "/" + bank_id
        self.sent = []

    def open(self):
        http("PUT", self.bank, {})
        http("PATCH", self.bank + "/config", {"updates": {"retain_extraction_mode":"concise",
                                                          "enable_auto_consolidation":False}})

    def submit(self, job, document_id, text):
        response = http("POST", self.bank + "/memories", {"async": True, "operation_id": job, "items": [
            {"document_id":document_id, "content":text, "context":"Явное сообщение Лины."}]})
        if not response["success"] or response["operation_id"] != job:
            raise RuntimeError("unexpected retain receipt")

    def wait_for(self, job, bank=None):
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            op = http("GET", (bank or self.bank) + "/operations/" + job)
            if op["status"] == "completed":
                return op
            if op["status"] in ("failed","cancelled","not_found"):
                raise RuntimeError(f"operation {job}: {op['status']}")
            time.sleep(.15)
        raise TimeoutError(job)

    def hits(self, query):
        return http("POST", self.bank + "/memories/recall", {"query":query,"max_tokens":1500})["results"]

    def recall(self, query):
        return [r.get("document_id") for r in self.hits(query)]

    def build_summary(self, rows):
        bank_id = "snap-" + uuid4().hex
        bank = self.root + "/" + bank_id
        http("PUT", bank, {})
        http("PATCH", bank + "/config", {"updates": {"retain_extraction_mode":"chunks",
                                                      "enable_auto_consolidation":False}})
        if rows:
            result = http("POST", bank + "/memories", {"items":[{"document_id":r["document_id"],
                        "content":r["text_value"]} for r in rows], "async":False})
            if not result["success"]:
                raise RuntimeError("snapshot ingestion failed")
        reply = http("POST", bank + "/mental-models", {"id":"summary", "name":"Сводка",
                     "source_query":SUMMARY_QUESTION, "max_tokens":500, "trigger":{"refresh_after_consolidation":False}})
        self.wait_for(reply["operation_id"], bank)
        return bank_id

    def summary(self, bank_id):
        return http("GET", self.root + "/" + bank_id + "/mental-models/summary")["content"]

    def erase(self, document_id):
        try:
            result = http("DELETE", self.bank + "/documents/" + document_id)
        except HTTPError as exc:
            if exc.code == 404:
                return
            raise
        if not result["success"]:
            raise RuntimeError("document deletion not acknowledged")

    def generate(self, query, texts):
        messages = [{"role":"system", "content":SYSTEM},
                    {"role":"user","content":json.dumps({"память":texts,"вопрос":query}, ensure_ascii=False)}]
        self.sent.append(messages)
        result = http("POST", os.environ["PILOT_GATEWAY_URL"] + "/answer/v1/chat/completions",
                      {"model":"google/gemini-3.5-flash","messages":messages},
                      {"Authorization":"Bearer " + os.environ["PILOT_GATEWAY_TOKEN"]})
        return result["choices"][0]["message"]["content"]
