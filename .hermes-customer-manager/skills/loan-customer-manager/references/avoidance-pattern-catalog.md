# Customer Avoidance Pattern Catalog

> Observed patterns from loan customer conversations where key questions are repeatedly deflected.

## Pattern 1: Information Substitution (信息替代)

**Definition:** When asked about topic X, the customer provides detailed information about topic Y instead.

**Observed in:** 陈志强 session — asked about loan purpose 11+ times, customer responded with: industry details, company name, main products, registration year, employee count, revenue, warehouse address, rent, downstream clients, payment cycle, accounts receivable, profit margin, net profit, payroll details, tax status.

**Detection signals:**
- Customer provides relevant-sounding but off-topic information
- Each response is substantive and truthful, just not about what was asked
- Customer appears cooperative (answering questions) while avoiding the target question

**Risk assessment:**
- Low-medium: Customer may be genuinely thinking through the question and providing context first
- Medium-high: If pattern persists across 5+ rounds, deliberate avoidance is likely
- High: If pattern persists across 10+ rounds after explicit framing as mandatory, strong avoidance

**Recommended response:**
1. Acknowledge the information provided (don't dismiss it)
2. Note the pattern internally: "Customer answered Y when asked X, round N"
3. After 3-4 rounds, explicitly name the avoidance: "I notice you've been providing other details when I ask about X"
4. After 5-6 rounds, reframe the question differently (e.g., "What problem is this loan solving?" instead of "What's the purpose?")
5. After 8+ rounds, state clearly that the information is a regulatory/approval hard requirement
6. After 10+ rounds, present binary choices: "Can you provide it, or can you not?"

## Pattern 2: Counter-Question (反问回避)

**Definition:** When asked about topic X, the customer asks a question about the process/product instead.

**Observed in:** 陈志强 session — asked about loan purpose, customer asked about interest rates instead.

**Detection signals:**
- Customer shifts from answering to asking
- The counter-question is related to the loan product but not the target topic
- Often appears early in the conversation (round 1-3 of avoidance)

**Risk assessment:**
- Low: May be genuine curiosity about the product
- Medium: If the counter-question appears right after a target question, likely deflection

**Recommended response:**
1. Answer the counter-question briefly
2. Immediately redirect: "To give you an accurate answer on that, I need to know X first"
3. Don't let the counter-question derail the information collection flow

## Pattern 3: Process Question Flooding (流程问题淹没)

**Definition:** After breaking through initial avoidance, customer floods the conversation with detailed process/logistics questions, each of which requires an answer but doesn't advance the application.

**Observed in:** 陈志强 session — after confirming the purchase order status, customer asked: approval timeline, online submission, material details (which version, how many months, company vs personal), disbursement method, batch drawdown, tax credit, legal status, shareholder structure, financial officer, etc.

**Detection signals:**
- Customer appears cooperative and engaged
- Each question is legitimate and requires an answer
- But the customer never commits to a specific action or timeline
- Pattern can continue indefinitely without reaching material submission

**Risk assessment:**
- Low: Customer may genuinely need to understand the process before committing
- Medium: If process questions replace action commitments across 5+ exchanges, may be procrastination

**Recommended response:**
1. Answer each question concisely (1-2 sentences max)
2. After each answer, redirect to the next concrete action
3. Propose a minimal first step: "Just send ID + business license today"
4. Build a timeline once customer commits
5. Don't let process questions become the entire conversation

## Pattern 4: Gradual Field Correction (渐进式字段修正)

**Definition:** Customer provides initial information, then progressively corrects multiple fields over subsequent rounds, often when asked about a different topic.

**Observed in:** 陈志强 session — when asked about purchase order, customer corrected: revenue (2000万→3000万), employee count (15→18), rent (2.5万→3万), company full name (推断→客户确认), founding year (2015→2014), minimum acceptable amount (120万→100万), payment cycle (45天→部分60天).

**Detection signals:**
- Multiple fields corrected over a short span
- Corrections often come when customer is avoiding a different question
- Customer explains corrections as "记错了" or "之前说少了"

**Risk assessment:**
- Low: Memory errors are common in verbal information provision
- Medium: If 5+ fields are corrected, information reliability is questionable
- Medium-high: If corrections consistently appear during avoidance of another question, may be deliberate distraction

**Recommended response:**
1. Accept all corrections without accusation
2. Record both old and new versions in the field change audit
3. Note the pattern: "Customer corrected N fields during avoidance of topic X"
4. Flag all corrected fields for written material verification
5. Do NOT treat corrections as fraud — they may be genuine memory errors

## Cross-Pattern Dynamics

### Avoidance → Breakthrough → Process Flooding

The most common sequence observed:
1. **Phase 1 (Avoidance):** Customer avoids key questions using Patterns 1-2
2. **Phase 2 (Breakthrough):** Customer finally answers, often with a qualifier ("合同还没签")
3. **Phase 3 (Process Flooding):** Customer shifts to Pattern 3, asking many process questions
4. **Phase 4 (Field Correction):** Customer corrects earlier information using Pattern 4

Each phase has different risk implications and requires different handling strategies.

### Avoidance Duration as Risk Signal

| Rounds of avoidance | Risk level | Interpretation |
|---------------------|------------|----------------|
| 1-3 | Low | Normal — customer may not have understood the question |
| 4-6 | Medium | Notable — customer may be uncomfortable with the topic |
| 7-10 | Medium-high | Significant — deliberate avoidance likely |
| 10-15 | High | Strong avoidance — major red flag for the specific topic |
| 15+ | Very high | Extreme avoidance — consider whether to proceed |

**Note:** Risk level for avoidance is topic-specific. A customer who avoids "loan purpose" for 10 rounds but answers all other questions promptly has a specific concern about purpose, not a general credibility problem.

---

*Based on analysis of 陈志强 (华强通达) session, May 2026*
