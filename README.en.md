[中文](README.md) | English

# AI Novel-Writing Platform

**You decide where the story goes. AI works out how to write it.**

![Product walkthrough](docs/demo.webp)

<sub>Product walkthrough with sample data. The interface is in Chinese, the language the platform writes in.</sub>

Chinese web novels run to hundreds of chapters. At that length, AI writers contradict themselves and forget what happened. This project plans, writes and reviews long fiction while keeping the story consistent.

## One idea in, a whole story out

Start with a single idea. The AI builds it up in layers, from story arc to stage to chapter. Each step follows from the last: what the hero wants now, which setups have not paid off, who has been missing for too long.

At a major turning point it stops and offers a few options, each with its own cost. **You choose, and the story changes course.**

![Plot map with a turning point open](docs/choice.webp)

<sub>The plot map. The diamond marks a turning point in chapter 5. The panel on the right shows the choice made and the paths not taken.</sub>

## Code runs the process, the model only thinks (Harness)

Models forget, invent things and act on their own. So code decides what happens next and whether to accept what the model returns:

- **Code picks the next step.** Progress is stored in the database, so a stopped run resumes where it left off.
- **Writing and review are separate.** A different agent reviews each chapter, and every comment must quote the text or it is dropped.
- **Secrets stay secret.** The reviewer knows about plot twists not yet revealed. Anything that would give them away is removed before the writer sees it.
- **Every record needs a source.** Each change to a character carries its chapter, its cause and the original sentence, checked by code.
- **Your words are protected.** If an AI edit touches a paragraph you wrote, code rejects it.

After each stage, the reviewer also rereads the whole arc and suggests structural changes: merge chapters, cut one, add one, or set up a turning point.

![Review suggestions drawn on the plot map](docs/review.webp)

<sub>Suggestions are drawn on the plot map. Here: merge chapters 16 and 17, and cut chapter 18. One click applies them.</sub>

## Three layers of memory (RAG)

**Record it accurately first, then you can find it accurately.** Before each chapter, the AI has three sources, from broad to exact, linked by chapter number:

1. **Story so far:** a summary from chapter one onward. Older parts are compressed more, so its length stays bounded.
2. **Change log:** how any character, relationship or item changed, and in which chapter.
3. **Original text:** go straight to the passage by chapter number, or search the whole book by meaning.

![Change log of one relationship](docs/changes.webp)

<sub>The change log, on the left, for one relationship: strangers at the start, then changes in chapters 10, 27 and 48.</sub>

### Results

Tested on a published web novel with 382 chapters and about 800,000 Chinese characters.

**Can it answer questions about earlier events?** Share of key points answered correctly, using only the material it was given:

| | 100 chapters | 382 chapters | 382 chapters, gap ≥ 100 |
|---|:---:|:---:|:---:|
| Summaries of the last 20 chapters | 13% | 8% | 4% |
| Story so far | 36% | 20% | 9% |
| **Story so far + retrieved text** | **94%** | **85%** | **82%** |
| Questions | 30 | 90 | 66 |

**Does retrieval find the right passage?** Hit@8, the share of questions where one of the 8 retrieved passages contains the answer:

| | 100 chapters | 382 chapters | 382 chapters, gap ≥ 100 |
|---|:---:|:---:|:---:|
| Keyword search | 50% | 32% | 25% |
| Vector search | 70% | 52% | 46% |
| **AI asks questions first, then vector search** | **83%** | **71%** | **66%** |
| Questions | 30 | 180 | 65 |

<sub>Gap: chapters between the one being written and the one holding the answer. In the first test, the exam questions were used directly as search queries, and the change log was not used. Questions, answers and grading were done by separate AI instances, with grading blind to the method. All questions were new, not ones used during tuning.</sub>

## Run it

Requires Python 3.10 or later.

```bash
git clone https://github.com/MrRunShu/novel-platform.git
cd novel-platform
pip install -e .
uvicorn --factory novel_platform.app:create_app
```

Open http://127.0.0.1:8000 and connect a model under 设置 (Settings), bottom left. Claude, GPT, Gemini, DeepSeek, Qwen, Kimi, GLM and local models are supported, and planning, writing and review can each use a different one.

## Tech

Python, FastAPI, SQLAlchemy, SQLite, LangChain, Vue 3. More than 4,000 automated tests.

Good places to start reading:

- Plot planning: [`outline/`](src/novel_platform/outline)
- Retrieval: [`recall/`](src/novel_platform/recall), [`writing/recall_ask.py`](src/novel_platform/writing/recall_ask.py)
- Story so far: [`story_so_far/`](src/novel_platform/story_so_far)
- Who can see what, and the state at any chapter: [`storage/setting_view.py`](src/novel_platform/storage/setting_view.py)
- Review and plot edits: [`writing/review.py`](src/novel_platform/writing/review.py), [`writing/route_ideas.py`](src/novel_platform/writing/route_ideas.py)

---

I am looking for an internship in AI agents: [aiqi.shuai@uzh.ch](mailto:aiqi.shuai@uzh.ch)
