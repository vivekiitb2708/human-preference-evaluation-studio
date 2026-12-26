# Using the studio

## Prepare your file

Each row needs a prompt and two answers. These column names are found automatically; you can pick others in the preview.

| Meaning | Names |
|---|---|
| Prompt | `prompt`, `instruction`, `question`, `query`, `input`, `context` |
| Answers | `response_a` and `response_b`, `answer_a`/`answer_b`, `output_1`/`output_2`, or `chosen` and `rejected` |
| Existing label (optional) | `label`, `preference`, `reference`, `winner`: A, B or tie |
| ID (optional) | `id`, `item_id`, `pair_id`, `uuid` |
| Models (optional) | `model_a` and `model_b`, for head-to-head results |

A prompt or answer can be plain text or a list of `{"role", "content"}` messages. If there is no prompt column, both answers must begin with the same conversation. Up to 50,000 pairs and about 30 MB per upload; add more files for more.

Existing labels are never shown to reviewers. Labels written as 0/1 or 1/2 are ignored with a warning, because datasets disagree on what they mean.

## Choose how many reviews

- **1 per pair** is fastest, but you cannot measure agreement.
- **2 per pair** finds disagreements. Good default.
- **3 per pair** also allows "more than half" to decide.

A pair is **open** until it has enough reviews, then **agreed** or **needs settling**. A lead's decision makes it **settled** and locks the reviews. If enough people skip a pair, it also goes to a lead. Skips do not count as reviews.

## Read the quality page

- **Agreement beyond chance** is Krippendorff's alpha for A, B and tie. A common rule of thumb is 0.8 for firm conclusions and 0.667 for tentative ones. The interval comes from resampling pairs and appears from 20 shared pairs.
- **Agreement is not correctness.** Two people can share a mistake.
- **Chose left** should be near half, because the order is random. It is flagged when a split that uneven would happen less than 1% of the time by chance, from 20 choices.
- **Longer answer won** warns you when a model may learn to be wordy.
- **Typical time** runs from when the pair was opened to when it was saved, so a break counts too.

## Export

| Choose | You get |
|---|---|
| DPO or a reward model | `prompt`, `chosen`, `rejected` |
| KTO | `prompt`, `completion`, `label` (two rows per pair) |
| Scores | `prompt`, `completion`, average `scores`, number of `reviews` |

Ties are left out of DPO and KTO files and counted in the report. The test split depends only on the prompt, so later exports keep each prompt in the same file.

`record.jsonl` holds reviewers' free-text reasons under random aliases. Check it for personal details before you share it.
