# Every Agent in Plain English, Followed Through One Tiny Example

## 0. How to read this

**The one-sentence idea.** The platform moves an old mainframe application to a modern one, the way a
removals company empties an old building into a new one.

| Team in the removals company | Agents in this project | Job |
|---|---|---|
| Surveyors and inventory clerks | Discovery agents (`agent_dis_*`), stages 1 to 3 | Walk the building, list everything, note how it is connected |
| Translators and writers | Documentation agents, stage 4 | Turn technical code into plain-language rules and diagrams |
| Receptionists | Question-answering agents, stage 5 | Answer "where is X?" from the notes |
| Architects | Design agents (`agent_fe_*`), stage 6 | Decide what the new building looks like |
| Builders | Build agents, stage 7 | Construct the new rooms |
| Inspectors | Proof agents, stage 8 | Check the new building behaves like the old one |

**The shared notebook.** Agents never phone each other. They all read from and write to one shared notebook,
the Neo4j knowledge graph. An agent finishes, writes what it learned into the notebook, and the next agent
starts by reading it. That is why order matters and why we can ask questions about the whole system later.

**Honesty notes**
- The example below is **hand-built** from each agent's documented purpose (its docstring, the agent
  registry, and its file and node names). I did not run the agents. Real outputs have different formats and
  more detail. The idea of each transformation is right, the exact text is illustrative.
- A few agents have nothing to do in this example (IMS, IDMS, CA7, the AWS and Google variants). They are
  still explained, marked **not used here**.
- A few explanations are inferred from file names only. Those are marked **inferred**.

---

## 1. The tiny example application: "Nightly Interest Posting"

A small bank runs this every night. Imagine the files below arrive in one ZIP.

**`INTCALC.cbl`** (the main COBOL program, simplified)
```cobol
       PROGRAM-ID. INTCALC.
       WORKING-STORAGE SECTION.
           COPY ACCTREC.
       01  WS-RATE      PIC 9V9999   VALUE 0.0150.
       01  WS-INTEREST  PIC S9(9)V99 COMP-3.
       PROCEDURE DIVISION.
       1000-PROCESS-ACCOUNT.
           IF ACCT-BAL > 100000
               MOVE 0.0250 TO WS-RATE
           ELSE
               MOVE 0.0150 TO WS-RATE
           END-IF
           IF ACCT-BAL > 0
               COMPUTE WS-INTEREST = ACCT-BAL * WS-RATE / 365
               EXEC SQL
                  UPDATE ACCOUNT SET BALANCE = BALANCE + :WS-INTEREST
                  WHERE ACCT_NO = :ACCT-NO
               END-EXEC
               CALL 'AUDMSG' USING ACCT-NO WS-INTEREST
           END-IF.
```
Notice `COMPUTE` has no `ROUNDED`, so COBOL **cuts off** (truncates) extra decimals. This matters at the end.

**`ACCTREC.cpy`** (copybook: the layout of one account record)
```cobol
       01  ACCT-REC.
           05  ACCT-NO    PIC X(10).
           05  ACCT-BAL   PIC S9(9)V99 COMP-3.
           05  ACCT-TYPE  PIC X(1).
```

**Other files in the ZIP**
- `AUDMSG.cbl`: a small program that puts an audit message on MQ queue `INT.AUDIT.Q`.
- `ACCTINQ.cbl`: a CICS online program for transaction `INQ1` that shows an account balance on a screen.
- `INQMAP.bms`: the green-screen layout used by `INQ1`.
- `ACCOUNT.dclgen` and `ACCOUNT.ddl`: the DB2 table `ACCOUNT(ACCT_NO, BALANCE, LAST_INT_DATE)`.
- `INTPOST.jcl`: the batch job. Step 1 runs `INTCALC` on VSAM file `PROD.ACCT.MASTER`. Step 2 copies the
  report with `IEBGENER`. Step 3 sends the report to a partner by FTP.
- A Control-M export: `INTPOST` runs daily at 22:00 after job `ACCTLOAD`.
- CICS definitions, MQ definitions, a software inventory CSV, and SMF usage records (the mainframe's own
  stopwatch logs).

**Five test accounts** used later to prove correctness

| Account | Balance | Why it was chosen |
|---|---|---|
| 0000000001 | 1,000.00 | normal small account |
| 0000000002 | 250,000.00 | high-balance tier |
| 0000000003 | 5,000.00 | ordinary, exposes rounding |
| 0000000004 | -50.00 | overdrawn, must earn nothing |
| 0000000005 | 100,000.00 | exactly on the threshold |

---

## 2. Stage 0 and 1: Intake and the building inventory

### `agent_dis_indexing` (the front desk)
- **Plain words:** opens the ZIP, sorts every file into "program" or "data layout", and files each in the notebook.
- **Example:** 8 source files in (the screen layout and the table script are left for their own agents), graph out: 4 `Program` cards (`INTCALC`, `AUDMSG`, `ACCTINQ`, `INTPOST` as a job)
  and 2 `DataModel` cards (`ACCTREC`, `ACCOUNT`). Each card keeps the program name, its raw code and its type.
- **Why:** nothing else can start until the notebook has an entry for every file.

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_dis_program_inventory` | Builds the **parts list**: every program, its language and size, and what it depends on | Table: `INTCALC` COBOL 38 lines uses `ACCTREC`, `ACCOUNT`, calls `AUDMSG`. `AUDMSG` and `ACCTINQ` listed. No orphans found | You cannot plan a move without knowing what exists |
| `agent_dis_call_graph` | Draws the **who-calls-whom map** | `INTPOST` to `INTCALC` to `AUDMSG`; and `INQ1` to `ACCTINQ`. Saved as a clickable diagram | Shows the blast radius if one program changes |
| `agent_dis_working_storage` | Lists every **named memory slot** the program uses, with a plain description | `WS-RATE`: "annual interest rate, 4 decimals, starts at 1.5%". `WS-INTEREST`: "one day's interest, 2 decimals" | Later agents quote these names exactly, so the AI does not invent them |
| `agent_dis_iewl_extractor` | Reads the **linker's packing list** (how programs were bundled into load modules and which alias names point to them) | Finds: load module `INTLOAD` has alias `INTCALC` | Jobs call programs by alias, so you must know the real program behind each name |
| `agent_dis_ibm_utilities` | Explains the **standard IBM tools** used in jobs | `IEBGENER` in step 2: "copies one file to another, nothing is changed" | Stops the team wasting time analysing tools that need no migration |

---

## 3. Stage 2: Data and interface extractors

These agents are mostly precise readers. They pull facts out of definitions rather than interpret meaning.

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_dis_crud_extractor` | Records which program **Creates, Reads, Updates, Deletes** which table | Matrix: `INTCALC` / `ACCOUNT` = **U**pdate. `ACCTINQ` / `ACCOUNT` = **R**ead | Tells you who owns a table and who depends on it |
| `agent_dis_db2_extractor` | Copies the **table catalogue**: columns, keys, indexes, storage | `ACCOUNT`: `ACCT_NO CHAR(10)` primary key, `BALANCE DECIMAL(11,2)`, `LAST_INT_DATE DATE`, index `XACCT1` | The new database must be designed from the real one |
| `agent_dis_ddl_extractor` | Reads the **table-creation scripts** | Same table, from `ACCOUNT.ddl`, in structured form including constraints | A second source to cross-check the catalogue |
| `agent_dis_vsam` | Describes **old-style data files** (VSAM) | `PROD.ACCT.MASTER`: KSDS (indexed), key `ACCT-NO` at position 0, length 10, record length 17 bytes | These files have no table definition. Layout lives in code and catalogues |
| `agent_dis_mq_extractor` | Lists the **message mailboxes** configured on the mainframe | Queue manager `QM1`, queue `INT.AUDIT.Q` (max depth 5,000), channel `QM1.TO.AUDIT` | The modern system must recreate these |
| `agent_dis_mqcall_extractor` | Finds **which programs post to or read which mailbox** | `AUDMSG` does `MQPUT` to `INT.AUDIT.Q`. Linked back to `INTCALC` | Links messaging to the code that uses it |
| `agent_dis_csd_extractor` | Reads **online (CICS) system definitions** | Transaction `INQ1` runs program `ACCTINQ`. URI mapping `/accounts/*` points to `INQ1` | Shows how screens and web calls reach programs |
| `agent_dis_cics_aux_extractor` | Reads the **recorded trace** of what online transactions really did | Trace of `INQ1`: `ACCTINQ` ran one SQL SELECT on `ACCOUNT` | Real behaviour confirms what the code suggests |
| `agent_dis_web_services_extractor` | Catalogues **web services** (SOAP, REST) | Finds the `/accounts/*` mapping and treats it as a REST endpoint into `INQ1` | Needed to plan modern API gateways |
| `agent_dis_api_extractor` | Records each **API and the program behind it** | API `GET /accounts/{id}` to backend CICS, transaction `INQ1`, host and port noted | Gives a clear API-to-backend map |
| `agent_dis_mapper_extractor` | Builds **catalogue entries for the API portal** from the above (must run after the API agent) | Portal entry: "Account Inquiry API, backend CICS `INQ1`, depends on `ACCOUNT`" | Lets the business browse APIs without reading code |
| `agent_dis_ims_extractor` | **Not used here.** For IMS databases: reads their structure (segments and parent-child links) | Nothing to extract: no IMS in this app | Needed for apps using IMS |
| `agent_dis_ims_crud` | **Not used here.** Finds which programs read or write which IMS segments | Nothing found | Same reason |
| `agent_dis_idms_extractor` | **Not used here.** For IDMS network databases: records and sets | Nothing found | Same reason |
| `agent_dis_idms_crud` | **Not used here.** Maps IDMS commands (OBTAIN, STORE...) to create/read/update/delete | Nothing found | Same reason |

---

## 4. Stage 3: Batch and operations picture

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_dis_jobdetails_extractor` | Reads **job scripts** (JCL) step by step | `INTPOST`: step 1 `INTCALC` reads `PROD.ACCT.MASTER`, writes `PROD.INT.REPORT`; step 2 `IEBGENER`; step 3 FTP | Batch jobs hold hidden dependencies (files, order) |
| `agent_dis_ftp` | Finds **files sent in or out** by FTP | Outbound daily transfer of `PROD.INT.REPORT` to a partner host | These links break silently if forgotten |
| `agent_dis_scheduler_controlm` | Reads the **Control-M schedule** | `INTPOST` daily 22:00, after `ACCTLOAD`, before `RPTDIST` | The new system must run in the same order and time |
| `agent_dis_scheduler_ca7` | **Not used here.** Same job for shops that use CA-7 instead of Control-M | Nothing found | Needed for CA-7 estates |
| `agent_dis_jobexec` | Reads the mainframe's **batch stopwatch logs** (SMF 30) | Last night `INTPOST` ran 22:00:05 to 22:14:12, 312 CPU seconds, 2.1M records | Sizes the new system and sets a performance bar |
| `agent_dis_tranexec` | Reads **online transaction stopwatch logs** (SMF 110) | `INQ1`: about 18,400 calls a day, average 0.12 s, busiest around 14:00 | Shows how much traffic the new API must handle |
| `agent_dis_lpar_extractor` | Reads **machine usage** (SMF 70) | Machine `PROD1` about 63% busy on average | Used to size the cloud environment |
| `agent_dis_software_list` | Lists **installed software and versions** | z/OS 2.5, CICS TS 6.1, Db2 13, Control-M 9.0 with vendors | Licensing, compatibility, cost planning |

**State of the notebook after stages 0 to 3:** about 10 cards (4 programs, 2 data layouts, 1 VSAM file,
1 job, 1 queue, 1 transaction and a few more) joined by lines such as *calls*, *updates*, *reads*, *sends to*.

---

## 5. Stage 4: Turning code into plain-language knowledge

### `agent_dis_document_generation` (the main writer, "Functional Artifacts Extractor")
- **Plain words:** reads one program and writes the documents a business analyst needs: business rules,
  program summary, program flow, CRUD report, user stories, requirements, test cases and more.
- **Example transformation:** raw lines `IF ACCT-BAL > 100000 MOVE 0.0250 ...` become
  *"Rule R1: an account whose balance is strictly more than 100,000 earns 2.5% a year; every other account earns 1.5%."*
- **How it checks itself (reflection loop):**
  1. Writer drafts: "Accounts **above or equal to** 100,000 get 2.5%."
  2. Reviewer compares with the source: "The code uses `>`. Exactly 100,000 gets 1.5%. Fix it."
  3. Writer redrafts with "strictly more than". Reviewer approves.
- **Why:** a second AI pass catches mistakes a single pass makes. The loop is capped at a couple of rounds so it cannot run forever.

Rules produced for `INTCALC`:

| Rule | Plain statement |
|---|---|
| R1 | Balance strictly above 100,000: 2.5% annual rate; otherwise 1.5% |
| R2 | Zero or negative balances earn no interest |
| R3 | Daily interest = balance x rate / 365, extra decimals cut off (not rounded) |
| R4 | Interest is added to the account balance in the `ACCOUNT` table |
| R5 | An audit message with account number and interest is sent to `INT.AUDIT.Q` |

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_dis_program_level_br` | Writes business rules for **each paragraph** of code | `1000-PROCESS-ACCOUNT` gets R1 to R5 mapped to line ranges | Finer detail for traceability |
| `agent_dis_enrich_bre` | Makes the rules **richer and clickable**, can ask a human a question | Replaces "balance" with "`ACCT-BAL` (account balance, packed decimal)" and links to the data dictionary | Business readers and developers can trace a rule to a field |
| `agent_dis_process_purpose` | Zooms out from one program to the **whole business process** | From the call chain: "Nightly process that calculates one day of interest for every positive account, credits it, audits it and ships a report" | Executives think in processes, not programs |
| `agent_data_lineage` | Tracks **where each value comes from and goes** | `ACCT-BAL` (file `PROD.ACCT.MASTER`) feeds `WS-INTEREST`, which is added to `ACCOUNT.BALANCE`, and `ACCT-NO` plus interest go to `INT.AUDIT.Q` | Answers audit questions: "where does this number come from?" |
| `agent_dis_validator_agent` | Lets a **human correct** a document and regenerates it | Analyst: "Say that the rate is annual and the year is 365 days." Rule R3 is rewritten with that detail | Experts fix AI output without touching code |
| `agent_dis_test_data_generation` | Invents **test records** from the copybook | Creates the 5 test accounts: normal, high balance, tiny, negative, exactly 100,000.00 | Good tests need edge cases, such as the threshold |
| `agent_dis_test_scripts_generation` | Writes **screen test scripts** from the copybook and screen layout | Script for `INQ1`: type account 0000000001, expect balance field shown | Online screens need testing too |
| `AWS_BR_Extractor_agent` | **Not used here** (AWS-hosted variant). Extracts business rules and files them in the notebook as "extracted rules" | Would produce R1 to R5 and link them to `INTCALC` | Same goal as the main writer on AWS-hosted setups |
| `AWS_BR_Validator_agent` | **Not used here.** Checks extracted rules against the real COBOL, with a draft-review-redraft loop | Would confirm R1 uses `>` | Quality control for that variant |
| `AWS_BR_UserStory_agent` | **Not used here.** Turns rules into user stories | Would write "As an account holder I want daily interest credited..." | Same, for that variant |

---

## 6. Stage 5: Asking the notebook questions

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_dis_analyzer` (the chat helper behind the ConvUI) | You ask in plain English, it **looks in the notebook** and answers | "Which programs update the ACCOUNT table?" It picks a ready-made lookup, or writes a graph query itself, and replies: "`INTCALC` updates it; `ACCTINQ` only reads it." | Nobody has to learn a query language |
| `agent_dis_generator` (inferred) | Appears to **match a request to the right agent and prepare the call** (registry name: Endpoint Extractor) | "Run the data-lineage agent for INTCALC" maps to the lineage endpoint and its inputs | Lets chat start agents instead of only answering |
| `agent_industry_agent` | Builds an **industry reference** (how banks normally do this) from public sources | Creates a standard flow for "deposit interest accrual" and stores it | Gives the design stage something to compare with |
| `agent_industry_analyzer` | The chat helper for that **industry reference** | "What do other banks do about tiered interest?" | Same as the analyzer, on industry knowledge |
| `agent_mat_integration` | **Not used here** (Google-hosted only). Hands the code to an external assessment tool and fetches its report | Would return a complexity assessment | Adds a third-party second opinion |

Two non-AI helpers also run in this area: `Wiki_Document_Generator` turns the notebook into a browsable
HTML wiki with diagrams, and `dashboard_viewer` shows the portfolio on one page.

---

## 7. Stage 6: Design agents (deciding the new building)

Everything from here uses the notebook as input. Many of these agents are deliberately **rule-based rather
than free-form AI**, so the same input gives the same plan.

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_fe_br_indus_mapping` | Matches **our rules to standard industry rules** | R1 maps to the industry rule "tiered interest on deposit accounts", category *Interest Calculation* | Proves we kept all standard behaviour and highlights anything unusual |
| `agent_fe_table_indus_mapping` ("DB Modeller") | Matches **our tables and columns to industry names** and drafts new database scripts | `ACCOUNT.BALANCE` becomes `deposit_account.current_balance`. A Postgres script and a diagram are produced | Builds a clean, standard database from the old one |
| `agent_fe_file_schema_builder` | Turns **old file layouts into modern table or JSON shapes** | The 17-byte VSAM record becomes `{account_no varchar(10), balance numeric(11,2), account_type char(1)}` | Packed-decimal files cannot be read by modern tools as they are |
| `agent_fe_file_transformation_mapping` | Works out **how batch programs read and write files** | JCL name `ACCTFILE` matches the program's `SELECT ACCT-FILE`; read in key order; outputs `PROD.INT.REPORT`. Suggests a reader and writer pairing for a modern batch framework | Files are wired together by name in JCL, and that wiring must be reconstructed |
| `agent_fe_integration_discovery` | Lists and **scores every connection to the outside world** | `INTCALC`: one database update, one queue write, one file read, plus FTP from its job. Score "medium" | Integrations are where migrations usually fail |
| `agent_fe_pattern_recognition` | Spots **recognisable code shapes and bad habits** | Shape: "read-process-write loop" (fits a standard batch step). Smell: SQL update inside a per-record loop. Readiness about 82% | Chooses the conversion approach per program |
| `agent_fe_data_profiling` | Inspects **data quality** and rates risk (READY, NEEDS ATTENTION, HIGH RISK) | `BALANCE` uses packed numbers that need converting. `LAST_INT_DATE` is never written by any program. Rating: NEEDS ATTENTION | Dirty data is found before the move, not after |
| `agent_fe_context_mapping` | Groups code into **business areas** (bounded contexts) | Area A "Account Servicing": `ACCTINQ`, table `ACCOUNT`. Area B "Interest Processing": `INTCALC`, `AUDMSG`. B depends on A's table | Good boundaries become good services |
| `agent_fe_service_decomposition` | Turns business areas into **separate deployable services** | `account-service` owns the `ACCOUNT` table. `interest-batch-service` calls it instead of touching the table directly | Two teams can change them independently |
| `agent_fe_api_design` | Designs the **web interface** each service offers | `GET /accounts/{id}` and `POST /accounts/{id}/interest-postings` with example request and response | The replacement for the screen and the SQL update |
| `agent_fe_event_storming` | Finds **business events** | Command `PostInterest`; events `InterestCalculated`, `InterestPosted`; rule: when interest is posted, send an audit message | Prepares event-driven design and replaces the MQ audit step |
| `agent_fe_data_strategist` | Picks the **data move method** and writes a runbook | `ACCOUNT` is updated nightly, so: full load, then keep in sync with change capture, validate, cut over. Steps ordered by dependency with risks | Moving live data is the riskiest step |
| `agent_fe_domain_data_modeler` | Draws the **new database properly** | Splits `account` and `interest_posting` (a history table). Versioned migration scripts and access rights included | Old tables mix concerns |
| `agent_fe_execution_planning` | Writes the **build order** | 1 data model, 2 `account-service`, 3 `interest-batch-service`, 4 parallel run, 5 cutover | Combines the earlier outputs into one plan |
| `agent_fe_external_coordinator` | The **project manager** (no AI inside) | Sees Context Mapping finished, creates an approval request for the Architect (48 hour limit). Service Decomposition waits for the sign-off. Tracks progress and conflicts | Humans approve key decisions, and the order is enforced |

---

## 8. Stage 7: Build agents

### `agent_fe_mainframe_to_modern_transpiler` (the translator)
- **Plain words:** rewrites COBOL paragraphs into Java and adds a "this came from" label.
- **Example output (first draft):**
```java
@TranslatedFrom("INTCALC:1000-PROCESS-ACCOUNT")
public void processAccount(Account acct) {
    BigDecimal rate = acct.balance().compareTo(new BigDecimal("100000")) > 0
            ? new BigDecimal("0.0250") : new BigDecimal("0.0150");
    if (acct.balance().signum() > 0) {
        BigDecimal interest = acct.balance().multiply(rate)
                .divide(BigDecimal.valueOf(365), 2, RoundingMode.HALF_UP);  // first draft
        accountClient.credit(acct.number(), interest);
        auditPublisher.send(acct.number(), interest);
    }
}
```
- **What changed and why:** packed decimal became `BigDecimal` (money must not use floating point); the SQL
  update became a call to `account-service`; the MQ call became an event publisher. The agent scored this
  paragraph **0.88 confidence** and noted: "COBOL `COMPUTE` without `ROUNDED` truncates. Rounding mode chosen
  by assumption." That note is the seed of the final story in stage 9.

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_fe_target_specs_generator` | Writes **detailed blueprints** for a Spring Boot app, with an architect and an engineer reviewing each other | Specs for `Account` (model), `AccountRepository`, `InterestService`, `AccountController` | Developers and code generators get a precise brief |
| `agent_fe_screen_react_converter` | Converts **green screens** into web pages | `INQMAP` becomes a React page with an account-number box and a balance display | Users keep an equivalent screen |
| `agent_fe_soap_rest_preprocess` | Prepares **web-service contracts** (WSDL files) into modern formats and sample messages | If `INQ1` had a WSDL, it yields a proto definition and a sample JSON request | Modern clients need clean contracts |
| `agent_fe_batch_schedular_config` | Converts **job schedules** to modern schedulers | "Daily 22:00 after `ACCTLOAD`" becomes `0 22 * * *` plus a workflow definition with the dependency, and a Kubernetes CronJob | Same timing and ordering in the new world |
| `agent_fe_batch_test_generator` | Writes **automatic tests for the batch step** | Tests for the five test accounts, a threshold test at 100,000.00, a restart test, skip and retry tests | The new job must be safe to re-run and recover |
| `agent_fe_tc_generation` | Creates **functional test cases** from the notebook | TC: "balance exactly 100,000.00 earns 1.5%". TC: "negative balance earns nothing" | Tests tied to business rules, not just code |

---

## 9. Stage 8: Proof, safety and reporting

This stage answers the one question that matters: **does the new system behave exactly like the old one?**

| Agent | Plain words | What happens to our example | Why this step |
|---|---|---|---|
| `agent_fe_golden_dataset` | Records the **old system's real answers** as the truth | Runs the mainframe on the 5 accounts and stores the results | You need a trusted answer key, not another AI opinion |
| `agent_fe_regression_suite` | Runs the **new system on the same inputs** and compares | See the table below | Finds differences automatically |
| `agent_fe_db2_equivalence` | Compares the **old and new database contents** | After the run, `ACCOUNT` balances match in Postgres once the fix below is applied | Data must match, not only the code |
| `agent_fe_file_equivalence` | Compares **old and new output files** | `PROD.INT.REPORT` and the Java report match line by line | Partners receive this file |
| `agent_fe_br_validator` | Checks the **Java still follows every business rule**, compiles it and can suggest fixes | R1 to R5 each located in the Java. Compile OK. Rule R3 flagged until rounding fixed | Ties code back to the written rules |
| `agent_fe_java_hardening` | A **security inspection** using standard scanning tools (no AI needed) | Finds a hard-coded database password in the generated config and swaps in an environment variable | AI-written code still needs security checks |
| `agent_fe_dashboard_generation` | Collects every check into **one release-readiness page** | Cards: equivalence, security, quality, test results. Gates must all pass | Gives managers a clear go or no-go |

**The proof in action: regression suite results**

Old system (truncates) vs first-draft Java (`HALF_UP` rounding):

| Account | Balance | Mainframe interest | Java v1 interest | Match |
|---|---|---|---|---|
| 0000000001 | 1,000.00 | 0.04 | 0.04 | yes |
| 0000000002 | 250,000.00 | 17.12 | 17.12 | yes |
| 0000000003 | 5,000.00 | 0.20 | 0.21 | **no** |
| 0000000004 | -50.00 | 0.00 | 0.00 | yes |
| 0000000005 | 100,000.00 | 4.10 | 4.11 | **no** |

Two of five differ by one cent. A human reading the Java would likely never notice. The suite flags it, the
transpiler's earlier note ("rounding assumed") explains why, and the fix is one word: `RoundingMode.DOWN`
instead of `HALF_UP`. After that, 5 of 5 match, the database and file equivalence checks pass, and the
dashboard turns green.

**Why a one-cent difference matters:** across millions of accounts and nightly runs it becomes real money,
and an auditor would ask why the new system disagrees with the old one.

---

## 10. The whole journey on one page

| Step | Agent family | Our example before | Our example after |
|---|---|---|---|
| 1 | Indexing | 8 loose files | 6 cards in the notebook |
| 2 | Inventory, call graph, working storage | cards | map of who calls whom, variable meanings |
| 3 | Data and interface readers | cards and code | tables, files, queues, screens and APIs linked to programs |
| 4 | Batch and operations readers | job script, SMF logs | schedule, run time, traffic and sizing facts |
| 5 | Documentation agents | COBOL lines | rules R1 to R5, process summary, lineage, tests |
| 6 | Question agents | notebook | plain-English answers on demand |
| 7 | Design agents | rules and facts | two services, API, events, new database, plan, approvals |
| 8 | Build agents | designs | Java code, specs, screen, schedule, tests |
| 9 | Proof agents | Java plus tests | one-cent bug found and fixed, release dashboard green |

---

## 11. Likely follow-up questions

- **Why so many small agents instead of one big one?** Each job is different (reading a log is nothing like
  designing a service). Small agents are easier to test, replace and re-run, and several are plain rule-based
  code with no AI at all, which keeps them cheap and repeatable.
- **Where does AI really matter in this chain?** Understanding intent (business rules, process purpose,
  lineage wording), proposing structure (contexts, services) and writing code. Reading definitions, scheduling
  and comparison are mostly deterministic.
- **What stops the AI from inventing things?** It is given the real facts from the notebook (variable names,
  layouts, tables), a second AI reviews the first, and the final authority is the old system's real output.
- **What would you show first in a client demo?** The call graph and business rules for one real program, a
  chat question answered from the notebook, then the regression table with the one-cent catch.
- **Which agents are not exercised by this example?** IMS and IDMS agents, CA-7, the AWS business-rule trio,
  the Google assessment agent, the industry knowledge agents, and the HTML wiki and dashboard helpers.
