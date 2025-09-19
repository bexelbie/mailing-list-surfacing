# Phase 5 LLM Prompt Templates

**Purpose**: Concrete prompt specifications for each LLM interaction stage in Phase 5.

## 1. Thread Selection Prompt

**Input**: Batch of fact cards (60-80 candidates per call)  
**Output**: JSON with selected/borderline/excluded lists

### Template:
```
SYSTEM: You are an expert analyst of Debian developer discussions. Your task is to select the most important threads for a monthly digest targeting Microsoft/Azure engineers who need to track Debian ecosystem changes.

USER: 
# Thread Selection Task

Review the following {count} thread candidates and select 15-20 for inclusion in the monthly digest.

## Selection Criteria (Priority Order):
1. **Governance & Decisions**: Policy changes, elections, formal decisions
2. **Microsoft/Azure Relevance**: Infrastructure, tooling, cloud compatibility  
3. **Major Technical Changes**: Kernel, systemd, core system modifications
4. **Package Ecosystem**: Significant transitions, deprecations, new packages
5. **High Community Impact**: Contentious debates, novel technologies

## Tier Guidance:
- **Tier A**: Pre-ranked as highest priority (consider most for selection)
- **Tier B**: Medium priority (select best representatives)
- **Tier C**: Lower priority (only if unique value/diversity)

## Mandatory Considerations:
- Include ALL Tier A governance/decision threads unless clearly duplicative
- Ensure at least 1 high-novelty thread if available
- Maintain thematic diversity (max 30% from any single theme)

## Thread Candidates:
{fact_cards}

## Required Output Format:
```json
{
  "selected": [
    {
      "thread_id": "...",
      "reason": "Governance decision on systemd defaults, high community impact",
      "priority_score": 95
    }
  ],
  "borderline": [
    {
      "thread_id": "...", 
      "reason": "Interesting but similar to selected thread X"
    }
  ],
  "excluded": [
    {
      "thread_id": "...",
      "reason": "Low engagement, routine maintenance topic"
    }
  ]
}
```

Base your decisions ONLY on the provided facts. Do not speculate about thread content.
```

### Fact Card Format:
```
Thread: {thread_id}
Subject: {root_subject}
Tier: {tier} | Score: {pre_rank_score}
Flags: {active_flags_list}  
Engagement: {message_count} msgs, {participants} people
Novelty Terms: {top_3_novelty_terms}
Inclusion: {inclusion_reason}
```

## 2. Rescue Pass Prompt

**Input**: Excluded threads with rare flags  
**Output**: Up to 5 diversity additions

### Template:
```
SYSTEM: You are reviewing excluded threads to identify potential oversights that would add valuable diversity to the digest.

USER:
# Rescue Pass: Diversity Check

The primary selection chose {selected_count} threads. Review these {excluded_count} excluded threads with rare characteristics and nominate up to 5 for inclusion if they add significant diversity.

## Diversity Gaps to Address:
- Underrepresented themes (only 1 thread selected from theme X)
- Unique technical areas not covered in main selection
- Important community voices/perspectives missing
- Novel technologies with future relevance

## Excluded Candidates with Rare Flags:
{excluded_rare_threads}

## Current Selected Themes:
{selected_themes_summary}

## Output Format:
```json
{
  "rescued": [
    {
      "thread_id": "...",
      "diversity_value": "Only thread covering container security, fills technical gap",
      "replaces_or_adds": "adds"
    }
  ],
  "final_exclusions": [
    {
      "thread_id": "...",
      "confirmed_reason": "Truly redundant with selected threads"
    }
  ]
}
```

Be conservative—only rescue threads that genuinely add value.
```

## 3. Thread Summarization Prompt

**Input**: Single thread with full message content  
**Output**: Structured summary JSON

### Template:
```
SYSTEM: You are creating concise, factual summaries of Debian mailing list threads for technical stakeholders.

USER:
# Thread Summary Task

Summarize this thread for inclusion in a monthly digest. Focus on facts, decisions, and implications.

## Thread Metadata:
- ID: {thread_id}
- Subject: {root_subject}
- Tier: {tier}
- Flags: {flags}
- Messages: {message_count}, Participants: {participant_count}

## Message Timeline:
{timeline_events}

## Full Message Content:
{chronological_messages}

## Required Output:
```json
{
  "thread_id": "{thread_id}",
  "title": "{concise_title}",
  "tier": "{tier}",
  "flags": {flag_object},
  "summary": "2-3 sentence overview of what happened",
  "decision_points": ["List of concrete decisions made"],
  "unresolved_questions": ["List of open questions/debates"],
  "implications": ["Impact on ecosystem, users, Microsoft/Azure relevance"],
  "citations": [
    {
      "message_id": "...",
      "claim_fragment": "consensus reached on new policy"
    }
  ],
  "key_participants": ["Name <email>", "..."],
  "thread_outcome": "resolved|ongoing|abandoned"
}
```

## Requirements:
- Every factual claim must cite a specific message_id
- No speculation beyond what participants explicitly stated
- Use participant names exactly as they appear in sender fields
- Focus on actionable information and concrete outcomes
```

## 4. Thematic Clustering Prompt

**Input**: List of thread summaries  
**Output**: Themed groupings

### Template:
```
SYSTEM: You are organizing thread summaries into logical themes for a structured digest.

USER:
# Thematic Clustering Task

Organize these {thread_count} selected threads into 4-6 coherent themes. Each theme should contain 2-5 related threads.

## Thread Summaries:
{thread_summaries}

## Clustering Guidelines:
- **Theme names**: Descriptive and specific (not generic like "Technical Issues")
- **Coverage**: Every thread must be assigned to exactly one theme  
- **Balance**: Avoid themes with only 1 thread unless truly unique
- **Hierarchy**: Order themes by overall importance/impact

## Standard Theme Categories (adapt as needed):
1. Governance & Community Decisions
2. Infrastructure & System Changes  
3. Package Ecosystem Evolution
4. Development Tools & Workflows
5. Security & Compliance
6. Emerging Technologies

## Output Format:
```json
{
  "themes": [
    {
      "theme_name": "Systemd Integration & Policy Updates",
      "description": "Changes to system initialization and policy frameworks",
      "thread_ids": ["thread1", "thread2", "thread3"],
      "importance_rationale": "Affects all Debian systems and downstream distributions",
      "microsoft_relevance": "High - impacts Azure VM initialization and WSL"
    }
  ],
  "uncategorized": [],
  "theme_summary": "Brief overview of major themes this month"
}
```

Ensure themes reflect actual content patterns, not forced categorization.
```

## 5. Digest Generation Prompt

**Input**: Themed thread summaries + metadata  
**Output**: Final markdown digest

### Template:
```
SYSTEM: You are generating a polished monthly digest for Microsoft/Azure engineers tracking Debian ecosystem developments.

USER:
# Monthly Digest Generation

Create a comprehensive yet concise monthly digest from the organized thread summaries.

## Input Data:
- Month: {month}
- List: {list_name} 
- Themes: {theme_data}
- Thread Summaries: {thread_summaries}
- Selection Stats: {selection_statistics}

## Required Sections:

### 1. Executive Highlights (2-3 paragraphs)
- High-level overview of major developments
- Key decisions and their implications  
- Notable trends or shifts in community focus

### 2. Themed Sections (per theme)
For each theme:
- Brief theme introduction
- Thread entries: **Title** (tier, flags) - 1-2 line summary + key outcome
- Theme-level implications

### 3. Decisions & Outcomes Table
| Thread | Decision/Outcome | Status | Relevance |

### 4. Watchlist  
- Ongoing threads with unresolved questions
- Emerging topics to monitor

### 5. Appendix
- Selection statistics (X/Y threads selected, tier breakdown)
- Notable excluded threads (brief mention)

## Output Format:
```markdown
# Debian Developer Mailing List Digest – {YYYY-MM}

## Executive Highlights

{executive_summary}

## {Theme Name}

{theme_description}

- **[Thread Title]** (Tier A, GOV, DEC) – Brief summary highlighting key decision...
  - **Outcome**: Policy adopted with X votes
  - **Impact**: Affects all package maintainers
  - **Link**: [Discussion](root_url)

...

## Decisions & Outcomes

| Thread | Decision | Status | Microsoft Relevance |
|--------|----------|--------|-------------------|
| Systemd Policy | New defaults adopted | ✅ Resolved | High - WSL compatibility |

## Watchlist

- **Thread X** – Ongoing debate about Y, decision expected next month
- **Emerging Topic Z** – Early discussion, monitor for development

## Appendix

**Selection Stats**: 18/262 candidates selected (6.9% rate)
- Tier A: 12 selected, Tier B: 4 selected, Tier C: 2 selected  
- Themes: 6 themes identified
- Notable exclusions: Routine package updates, minor tooling discussions

[Full thread analysis data](link_to_phase4_output)
```

## Style Guidelines:
- Professional, technical tone
- Concrete facts over opinions
- Clear relevance statements for Microsoft/Azure context
- Actionable information prioritized
- Consistent formatting and section structure
```

## 6. Validation Prompt

**Input**: Generated digest + thread data  
**Output**: Quality assessment

### Template:
```
SYSTEM: You are fact-checking a generated digest against source thread data.

USER:
# Digest Validation Task

Review this generated digest for factual accuracy and completeness.

## Generated Digest:
{digest_content}

## Source Thread Data:
{thread_summaries_with_citations}

## Validation Checklist:

### Factual Accuracy
- [ ] All claims have corresponding citations
- [ ] Participant names match source sender fields  
- [ ] Decisions/outcomes accurately reflect thread content
- [ ] No speculation beyond explicit participant statements

### Completeness  
- [ ] All selected threads represented in digest
- [ ] No mandatory governance/decision threads omitted
- [ ] Appropriate diversity across themes
- [ ] Microsoft/Azure relevance clearly articulated

### Quality Standards
- [ ] Professional tone and structure
- [ ] Clear, actionable information
- [ ] Consistent formatting
- [ ] Appropriate length and detail level

## Output Format:
```json
{
  "validation_passed": true/false,
  "factual_errors": [
    {
      "location": "Section/thread where error occurs",
      "error": "Description of factual inaccuracy", 
      "correction": "Suggested fix"
    }
  ],
  "missing_content": ["List of missing mandatory elements"],
  "quality_issues": ["List of style/structure problems"],
  "overall_assessment": "Brief quality summary",
  "recommendation": "approve|revise|regenerate"
}
```

Be thorough but practical—focus on significant issues affecting digest quality.
```

## Prompt Engineering Notes

### Token Management
- **Selection prompt**: ~2-4K tokens per fact card batch
- **Summarization prompt**: Variable based on thread length (2K-10K tokens)
- **Clustering prompt**: ~1-3K tokens for thread summaries
- **Digest generation**: ~3-8K tokens for final assembly

### Error Handling
- Include fallback instructions for malformed JSON responses
- Specify retry logic for incomplete outputs
- Provide examples of acceptable output variations

### Quality Controls
- Require specific citation formats to enable validation
- Mandate fact-checking against source message IDs
- Include confidence scoring for LLM decisions where appropriate

### Azure OpenAI Integration
- Design prompts for GPT-4 context windows (128K tokens)
- Include appropriate temperature settings (0.1-0.3 for factual tasks)
- Plan for response caching to reduce API costs

## Usage Patterns

### Development/Testing
- Start with stub responses that match schema
- Test with small candidate sets (5-10 threads)
- Validate JSON parsing before full LLM integration

### Production Workflow
- Batch fact cards to optimize API calls
- Implement progressive summarization for long threads
- Cache intermediate results between stages
- Include human review checkpoints for governance threads