# Shorts rule gate

[![tests](https://github.com/callumparker-ai/shorts-rule-gate/actions/workflows/tests.yml/badge.svg)](https://github.com/callumparker-ai/shorts-rule-gate/actions/workflows/tests.yml)

A quality gate for short vertical videos. Before a clip is offered to a person for approval, it is checked against a written rulebook: free, exact checks first, then one AI check with Claude. A clip that fails is held with one plain reason. A clip that passes goes into an approval queue. Nothing is ever posted without a person saying yes.

This is a cleaned-up, standalone version of the gate I run every day in my own business. When my live stream recording ends, a job finds the best moments, cuts them into Shorts and puts each one through this gate. The ones that pass arrive in Discord as cards with an Approve button, and only an approved card is posted.

## The problem

AI is good at finding candidate clips, but it also produces clips that start too slowly, end mid-sentence, repeat something already posted or never actually make their point. Checking every clip by eye takes longer than making them. Checking them with an AI model costs money on clips that obviously fail.

## How it works

The rules run cheapest first and the gate stops at the first failure:

| Rule | What it checks | Cost |
|---|---|---|
| LENGTH | Between 15 and 30 seconds | Free |
| ORDER | Recorded no more than 10 days ago | Free |
| FIRST_SECOND | The on-screen hook is actually spoken at the start, and the first word starts by 2.5 s | Free |
| SPEECH | No silence over 2 s, and at least 80% of the clip is speech | Free |
| ENDING | Ends on a finished sentence | Free |
| FRESH | Not the same moment as anything posted in the last 30 days (shared 5-word runs) | Free |
| CONTENT | Claude: does it make one complete point, the situation and then the lesson? | One API call |

Design choices worth pointing out:

- **Free checks first, AI last.** The paid check only runs on clips that could actually pass. The tests prove a failing clip never reaches the AI.
- **One clear reason.** Stopping at the first failure means every held clip has one plain line explaining why, which is what you want when reviewing a queue on your phone.
- **Structured AI output.** The Claude check answers through a tool with a fixed schema (`complete: true/false`, `why`), so there is no free text to parse and no "maybe".
- **People stay in charge.** Passing every rule only earns a place in the approval queue.
- **Model choice by testing, not guessing.** In my live version I ran Claude Haiku and Claude Sonnet side by side on the same clips. Haiku flagged 49 chart changes against Sonnet's 6, so the AI checks run on Sonnet. Everything before the AI check is free, so the total stays cheap.

## Try it

```
pip install anthropic                     # only needed for the AI check
python rule_gate.py examples/good_clip.json --no-ai --today 2026-12-11
#  PASSED every rule: 2026-12-10_clip03 is waiting for approval

python rule_gate.py examples/cut_off_clip.json --no-ai --today 2026-12-11
#  HELD  ENDING: ends mid-sentence on 'is'

python rule_gate.py --queue
python rule_gate.py --approve 2026-12-10_clip03
```

Drop `--no-ai` and set `ANTHROPIC_API_KEY` to include the Claude check. `--today` replays a past day so the sample clips do not go stale.

## Input format

A clip is JSON with its timed transcript (any speech-to-text tool that gives word timings will do):

```json
{
  "key": "2026-12-10_clip03",
  "hook": "Why your first trade of the day keeps losing",
  "recorded": "2026-12-10",
  "duration": 25.48,
  "words": [{"w": "Why", "start": 0.4, "end": 0.78}, {"w": "does", "start": 0.82, "end": 1.2}]
}
```

## Run the tests

No API key needed: the Claude check is replaced by a fake.

```
python -m unittest -v
```

## What the full version adds

The version I run also checks the audio level, reads the picture to make sure the chart on screen matches what is being said, checks the cover frame (eyes open, face sharp, inside the safe zone) and screens captions against a wording list. Those parts depend on my own recording setup, so they are left out here.
