# Primer roadmap (final plan, December 2026)

## Goal
Any YouTube video of any genre, and any GitHub repo, taught so deeply and clearly that a learner understands it without watching.
Short pages, nothing skipped, extra background knowledge (labelled), real code for repos, understanding of live demos. All text in English.

## Why the first version was shallow (found in the code)
1. One call wrote a whole 35-40 minute lesson, and the prompt asked for "3-4 sentences", "2-3 mistakes", "short subsections".
2. `_target_lessons` capped a course at 14 lessons, so an 8-hour video became lessons of about 34 minutes.
3. Course planning saw only a 1-2 sentence digest per 10-minute segment, so concepts were lost before lessons were designed.
4. The prompt itself asked for "Where to watch" pointers, sending the learner back to the video.
5. A repo lesson received at most 4 files chosen from one-line roles, each cut at 12,000 characters; a markdown doc was explained as "the code".
6. The transcript has no screen content, so live demos were not taught.
7. Diagram edge labels were unreadable (white on white) and node labels were clipped.

## Teaching design (v5, step 1)
A lesson is a sequence of short pages (80-150 words, one idea). Coverage rule: every concept, term, step, command, number and example in the
lesson's transcript is taught, at least one page per minute of video. Per concept: why it exists, the idea (analogy), how it works, in this
project (what was done in the video), the code (repos only, copied exactly), common confusion. Every two or three concepts a `Go deeper` page
with background knowledge that is not in the video. One diagram, recap, five check questions, answers.

## Steps
1. DONE and checked on the real PC: v5 page lessons, page outline in the sidebar, page counter. Result: too many tiny pages, generic content, mermaid error bomb, no scroll to top.
2. DONE in code (v6), not yet run on real Gemini: concept-based planning (digest lists concepts with times), no lesson cap (`MAX_LESSON_SEGMENTS = 2`, about 10-20 minutes), faithful lessons (follow the speaker, one page per concept, background only as a short labelled note), coverage meter (self-reported ids checked against the lesson text, no extra call; missed concepts carry over to the next lesson if it is generated after it), scroll to top, mermaid only on the Diagram page.
3. DONE in code: Delete course (confirm first), Rebuild lesson (one request).
4. DONE in code: real code only (doc files are labelled DOCUMENT and never taught as code), speaker-mentioned files and functions matched to the repo and excerpted, Project map page, repository-only mode. Then playlists (still open).
5. Screen notes: for stretches with little spoken text, send that 2-5 minute clip of the public YouTube video to Gemini (start_offset/end_offset, low fps) and feed the description into the lesson. At most a few clips per lesson; fall back to text only if it fails. Test on the RAG marathon first.
6. Genre blueprints: finer kinds (tutorial, lecture, science explainer, history/documentary, how-to/DIY, talk/podcast, review, other) with page types per kind; replace the old fixed templates.
7. Step-through animations (code trace, flow, timeline) from a JSON spec; several diagrams per lesson and a step control are DONE; code trace and timeline animations are still open.
8. Evaluation: label 40-50 videos by kind and measure classification accuracy; sample pages and measure how many claims are supported by the transcript; coverage percentage; small pre/post quiz pilot.

## Feedback from the first real use (December 2026)
A friend said the lessons felt like "the AI read the topic and explained it by itself, not the video". Cause: the v1-v5 prompts said "teach the concepts, do not narrate the video" and added generic page types. v6 reverses this: follow the speaker's order, examples, commands and numbers; background knowledge is a short labelled note, under 15% of a lesson. Still open: repository code is not yet matched to what the speaker shows (step 4), and live demos with little speech are not understood (step 5).

## Research facts (checked December 2026, re-check before relying on them)
- Free Gemini keys: reports (forum, third-party) say about 20 requests per day per model for gemini-3.6/3.7/3.8 Flash (quota is per project per model, resets at midnight Pacific) and about 500 for Flash-Lite; about 5 requests per minute. Check the real numbers in Google AI Studio. Primer already spreads load by trying several models (comma-separated PRIMER_MODEL).
- Google Search grounding is not available on free Gemini 3.x API keys (a Google reply on the forum).
- YouTube URL input: public videos only; free tier at most 8 hours of YouTube video per day; roughly 100 (low resolution) to 300 (default) tokens per second of video; clipping with start/end offsets exists. Agentic video understanding exists on newer models (not needed yet).
- google-genai 3.9.0 (the pinned version) has `GenerateContentConfig.max_output_tokens`, `thinking_config` (`thinking_budget`, `thinking_level`), `generate_content_stream` and `VideoMetadata(start_offset, end_offset, fps)` (verified by inspecting the installed package).

## Honest limits
Purely visual content with no speech cannot be fully taught from audio; screen notes help but are not perfect. "100% understanding" cannot be promised; measure coverage and check questions instead.
