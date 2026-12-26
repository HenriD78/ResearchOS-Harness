"""Explicit offline mode. Exercise real reading checks with two synthetic papers."""

import json
from dataclasses import replace
from time import sleep

from researchos import read
from researchos.contracts import Passage, Route
from researchos.core.providers.base import ProviderError
from researchos.read.skill import Reading

from . import fixtures


def plugins():
    discovery, fake_reader, comparison = fixtures.plugins()
    reader = read.plugin()

    def passages(paper, query, k=4, queries=None):
        # The comparison fixture consumes the first, short measurement.
        first, = fake_reader.tools["passages"](paper, query)
        score, split = first.text.split()
        explanation = Passage(id=paper.id + "-b", paper_id=paper.id, page=1,
                              text=f"Retrieval accuracy was {score}. We evaluated on the {split} split.")
        return [first, explanation][:k]

    return [discovery, replace(reader, tools={**reader.tools, "passages": passages},
                               version="demo-1"), comparison]


class OfflineModel:
    def generate(self, prompt, schema):
        if schema is Route:
            return Route(mode=None)
        if schema is Reading:
            excerpts, _ = json.JSONDecoder().raw_decode(prompt.rsplit("\nPassages:\n", 1)[1])
            source = excerpts[-1]
            return Reading.model_validate({"answered": True, "claims": [
                {"statement": sentence + ".", "quote": sentence, "passage_id": source["passage_id"]}
                for sentence in source["text"].rstrip(".").split(". ")
            ]})
        raise ProviderError("This operation needs a live model.")

    def generate_stream(self, prompt, schema, on_text):
        result = self.generate(prompt, schema)
        text = result.model_dump_json()
        for start in range(0, len(text), 20):
            on_text(text[start:start + 20])
            sleep(0.06)  # Make both citation checks visible in the synthetic demo.
        return result
