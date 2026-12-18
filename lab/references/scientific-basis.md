# Scientific basis of the lab skill

Written 2026-12-18 against SKILL.md version 0.3.0. This file records which parts of the lab method have support in the literature, which do not, and what should change. It does not change the runner or SKILL.md.

## How the search was done

Google Scholar was tried first, as requested, and it blocked automated access. `https://scholar.google.com/scholar?q=strong+inference+Platt+1964` returned a captcha page ("show that you are not a robot", "the system cannot perform the operation now") through the fetch tool, and a second Scholar query sent with curl in the same minute got the same captcha page. It was not retried after that. No citation counts from Scholar are given anywhere in this file for that reason.

Papers were then taken from open full-text sources: USENIX, arXiv, PubMed Central, university and author pages, and the Kent and McGill repositories. Each PDF was downloaded, converted to text and read. Every URL below is one that was fetched in this task and returned the document.

READ STATUS means:

- **full text read**: the whole body was read, start to end.
- **partial**: the abstract and introduction were read, plus the sections named in the entry. Claims are taken only from those sections.
- **abstract only**: listed apart, at the end, and not used for any recommendation.

Strength is about how much weight the paper can carry for a rule in this skill: strong, moderate or weak, with one reason.

Count: 5 read in full, 16 read partially, 1 abstract only, 2 that could not be accessed.

---

## 1. Hypothesis testing, strong inference, confirmation bias

### 1.1 Platt (1964), Strong Inference

Platt, J. R. (1964). Strong inference. Science, 146(3642), 347-353.
URL: https://pages.cs.wisc.edu/~markhill/science64_strong_inference.pdf (a transcription from microfilm; the copy itself warns that punctuation may differ from the original)

READ STATUS: full text read.

What it says: Platt argues that fields that move fast apply one routine to every problem: write alternative hypotheses, design a crucial experiment whose outcomes exclude one or more of them, run it to get a clean result, and repeat on what is left. He adds Chamberlin's "multiple working hypotheses" as the cure for attachment to a single explanation, and "The Question" as a test for any claim: what experiment could disprove the hypothesis, and what hypothesis does the experiment disprove. He also says that a conclusion that is not an exclusion is insecure and must be rechecked.

Where: the four steps are on p. 347. Chamberlin and multiple hypotheses, p. 350. A theory that excludes nothing is not a theory, p. 351. "The Question", p. 352.

Rule for the skill: this is the source of the Method section and of principles 2, 3 and 4, and it matches them well. Step 3 ("a clean result") is the part the skill covers with HL and invalid runs. Nothing to change, but see section (b) below: the claim that the method is faster is Platt's opinion.

Strength: weak as evidence, strong as a definition. It is an essay in a top journal with historical examples chosen by the author and no data, no comparison group and no measurement of speed.

### 1.2 Nickerson (1998), Confirmation bias

Nickerson, R. S. (1998). Confirmation bias: a ubiquitous phenomenon in many guises. Review of General Psychology, 2(2), 175-220.
URL: https://pages.ucsd.edu/~mckenzie/nickersonConfirmationBias.pdf

READ STATUS: partial. Read: opening section, "Restriction of attention to a favored hypothesis", the passage on Wason's 2-4-6 task, the passages on overconfidence and on training people to consider alternatives. Not read: most of the practical-context sections and the theory discussion (the paper is 46 pages).

What it says: a review of several decades of experiments. People tend to look only at how likely the evidence is under the hypothesis they hold, and not under the alternatives. An observation that every hypothesis would produce tells nothing, and with only one hypothesis in mind there is no way to see that. In Wason's task people tested only cases that fit their rule and so could not find out it was wrong. Asking people to give reasons against their own position reduced overconfidence in several studies, but did not remove it.

Where: section "Restriction of attention to a favored hypothesis" (likelihood ratio and diagnosticity); the Wason 2-4-6 description in the section on positive-case testing; the closing section on reducing the bias.

Rule for the skill: this is the best support for principle 4 (drop a scenario where every hypothesis predicts the same) and for the Method sentence that one hypothesis tested alone tends to get confirmed. It also supports asking, for the surviving hypothesis, "what result would show this is wrong" once more before the summary is written.

Strength: moderate. A widely used review in a peer-reviewed journal, but it is a narrative review of laboratory psychology tasks, not of troubleshooting, and the review itself reports that debiasing only partly works.

### 1.3 Nosek et al. (2018), The preregistration revolution

Nosek, B. A., Ebersole, C. R., DeHaven, A. C., and Mellor, D. T. (2018). The preregistration revolution. Proceedings of the National Academy of Sciences, 115(11), 2600-2606. (Journal and year are on the page read; volume and pages are the usual citation and were not checked there.)
URL: https://pmc.ncbi.nlm.nih.gov/articles/PMC5856500/

READ STATUS: partial. Read: abstract, the sections on prediction against postdiction, "Preregistration distinguishes prediction and postdiction", "Preregistration in practice", challenges 1, 2, 5, 7, 8 and 9, and the conclusion. Not read: challenges 3, 4 and 6 and the section on incentives.

What it says: an explanation built after seeing the data (postdiction) and a prediction made before are different kinds of evidence, and people mix them up because of hindsight. Writing the questions and the analysis plan before the outcome is seen keeps them apart. The goal is not to forbid exploration but to label which is which. When the plan has to change, a recorded deviation with its reason keeps most of the value. Competing predictions inside one plan are called a good property that leads to strong inference.

Where: paragraphs on postdiction near the start; "Challenge 1: Changes to procedure during study administration"; "Challenge 8: Competing predictions"; conclusion.

Rule for the skill: supports principle 3 as it is (prediction and refutation criterion stored before the run). It suggests two additions: a deviation is recorded with a reason instead of only being flagged as an edit, and any explanation invented after a run is labelled as not yet tested until a new run tests it.

Strength: moderate. A peer-reviewed methods paper in PNAS, argued from earlier evidence, with no new experiment. It also describes registration in an independent registry, which a timestamp in a local file is not.

---

## 2. Scientific debugging and the hypothesis-driven approach in software

### 2.1 Alaboudi and LaToza (2020), Using hypotheses as a debugging aid

Alaboudi, A., and LaToza, T. D. (2020). Using hypotheses as a debugging aid. arXiv:2005.13652.
URL: https://arxiv.org/pdf/2005.13652

READ STATUS: full text read.

What it found: in a controlled study, 20 developers debugged three small defects and wrote their hypotheses at three stages. They produced few hypotheses, a median of two per defect, and most were wrong: 11% correct at the first stage and 39% overall. Having a correct hypothesis by the second stage made success about five times more likely. Giving developers likely fault locations did not help. Giving them candidate hypotheses with a way to test each made success about six times more likely (p = 0.0388), and that was a better predictor than years of experience.

Where: section V.A (number and correctness of hypotheses, the factor of 5, p = 0.01), V.B (fault locations, no effect), V.C (potential hypotheses, factor of 6). Limits in section VI.

Rule for the skill: three things. First, the true cause is often missing from the first list, which supports principle 12 ("if every hypothesis is refuted, go back to the reading") and argues against treating the last survivor as proven only because its rivals fell. Second, step 1 of the workflow (search earlier labs and gotchas) should feed the hypothesis list directly: each hit becomes a candidate hypothesis with its test. Third, a hypothesis must be concrete enough to test; the paper scored vague ones ("something in the library") as wrong.

Strength: moderate. Controlled design with a Latin square and two independent coders (kappa 0.76), but 20 participants, graduate students, programs of 36 to 45 lines, and a preprint as read.

### 2.2 Parnin and Orso (2011), Are automated debugging techniques actually helping programmers?

Parnin, C., and Orso, A. (2011). Are automated debugging techniques actually helping programmers? Proceedings of ISSTA 2011.
URL: https://chrisparnin.me/pdf/parnin-issta11.pdf

READ STATUS: full text read.

What it found: 34 developers debugged two programs with and without a ranked list of suspicious statements. The tool helped only the experienced developers and only on the easier task. Changing the rank of the faulty statement made no significant difference. Developers did not read the list in order, and after they first opened the faulty statement they spent on average another ten minutes (61% of their time) before they understood it. The authors conclude that seeing the faulty line is not the same as understanding the fault. Developers without the tool sometimes patched the symptom instead of the cause.

Where: section 5 (results for hypotheses 1 to 3 and research questions 1 and 2); section 6, observation 1 (fix the fault, not the failure) and implications 1 to 3; threats to validity at the end.

Rule for the skill: a pointer to a location (a line in a diagnostic, a setting in the fidelity table) is a lead, not an explanation. The lab should still state the mechanism and show it with a counter and an error string, which is principle 9. It also supports checking that a proposed fix removes the cause and not only the symptom: the reversal step should undo the suspected cause itself, not add a workaround.

Strength: moderate. Peer-reviewed at ISSTA and it tests a field-wide assumption with real people, but the samples are small, the participants are students, and several of its own results are not statistically significant.

---

## 3. Reproduction and minimization of failures

### 3.1 Zeller and Hildebrandt (2002), Simplifying and isolating failure-inducing input

Zeller, A., and Hildebrandt, R. (2002). Simplifying and isolating failure-inducing input. IEEE Transactions on Software Engineering, 28(2), 183-200. (Volume and issue are printed in the copy read; the page range is the usual citation and is not printed in that copy.)
URL: https://www.st.cs.uni-saarland.de/papers/tse2002/tse2002.pdf

READ STATUS: partial. Read: abstract, introduction, the definitions of test outcomes and of 1-minimality, the description of the halving strategy and what to do when neither half fails, the complexity propositions, the comparison with the earlier dd algorithm, and the discussion of monotonicity. Not read in detail: the proofs and most of the case-study tables.

What it found: delta debugging reduces a failing input, or the difference between a passing and a failing run, to a set where removing any single element makes the failure go away (1-minimal). Every test has three outcomes, not two: pass, fail, or unresolved. When neither half reproduces the failure, the algorithm does not stop: it splits into more, smaller subsets and also tests their complements. With no unresolved outcomes the search is a binary search; unresolved outcomes are what make it expensive. A Mozilla crash after 95 user actions was reduced to 3 actions, and 896 lines of HTML to one line, in 139 test runs.

Where: abstract (the Mozilla numbers); the definition of the test function with three outcomes (POSIX 1003.3: pass, fail, unresolved); definition 10 (n-minimal); propositions 12 and 18 (worst and best case); the closing discussion "Undoing changes" (the monotonicity assumption and an HTML tag example where it fails).

Rule for the skill: `bisect_changes` in the runner is the simple binary case. Three gaps against the paper. It has no "unresolved" outcome, so a lab error inside the bisection is read as "symptom absent". It returns None when neither half reproduces, where ddmin would go on with smaller subsets and complements. And it assumes monotonicity (adding a change never removes the symptom) without saying so or checking it.

Strength: strong. Peer-reviewed in IEEE TSE, with a formal definition, proofs and several real case studies. Its limits are stated by the authors.

### 3.2 Mu et al. (2018), Reproducibility of crowd-reported security vulnerabilities

Mu, D., Cuevas, A., Yang, L., Hu, H., Xing, X., Mao, B., and Wang, G. (2018). Understanding the reproducibility of crowd-reported security vulnerabilities. Proceedings of the 27th USENIX Security Symposium.
URL: https://www.usenix.org/system/files/conference/usenixsecurity18/sec18-mu.pdf

READ STATUS: partial. Read: abstract, introduction with the key observations, the sections on missing information against reproducibility, and the start of the troubleshooting section and of the survey. Not read: the per-case studies and most tables.

What it found: five analysts tried to reproduce 368 reported memory-error vulnerabilities and spent 3,600 hours. From a single report the success rate was between 4.5% and 43.8%. With every public source combined it was 54.9%, and 95.1% of the cases still lacked at least one needed piece of information. Installation options and configuration were missing in more than 87% of reports, but defaults usually filled that gap. What blocked reproduction was a missing software version, a missing input file, or a missing trigger method (26.4%). With manual debugging the rate reached 95.9%. Reading reports of similar cases was a useful way to recover what was missing.

Where: "key observations" in the introduction; the section on missing information against reproducibility; the paragraph that opens the troubleshooting section.

Rule for the skill: a failed reproduction says little by itself. The usual reason is missing information, which is exactly the HC hypothesis. The gap list in `reading.md` should name four fields every time: exact version, the trigger (what the customer did, in what order), non-default configuration, and platform. When the symptom does not reproduce, the next step is to ask for the missing field, not to conclude that the hypothesis is refuted.

Strength: strong for the claim that non-reproduction usually comes from missing information (large sample, real effort measured, a survey of 43 professionals that agrees). Moderate for transfer, because the domain is memory-error exploits and not service configuration.

---

## 4. Flaky behaviour, nondeterminism and how many runs

### 4.1 Hanley and Lippman-Hand (1983), Interpreting zero numerators

Hanley, J. A., and Lippman-Hand, A. (1983). If nothing goes wrong, is everything all right? Interpreting zero numerators. JAMA, 249(13), 1743-1745.
URL: https://jhanley.biostat.mcgill.ca/Reprints/If_Nothing_Goes_1983.pdf

READ STATUS: full text read (3 pages, read as page images).

What it found: seeing an event zero times in n independent trials does not mean the rate is zero. With 95% confidence the true rate can be as high as about 3/n (the "rule of three"). The exact limit comes from solving (1 - rate)^n = 0.05, which gives 1 - 0.05^(1/n). The rule of three is close to exact above n = 30 and a little pessimistic below. For 99% confidence the numerator is 4.6. The authors also note that people give a rate the same trust whatever the denominator.

Where: p. 1744, section "Making inferences: the rule of three", equation 1 and table 2. Table 2 gives the rate that zero events rule out: 0 of 10 rules out only rates above 26%, 0 of 20 above 14%, 0 of 30 above 10%, 0 of 100 above 3%.

Rule for the skill: principle 10 says to compare rates "over about 10 runs per arrangement". Ten clean runs leave room for a symptom that happens one time in four. Every "did not happen" result should be written with its denominator and its upper limit, for example "0 of 10, so it happens in fewer than 26% of runs at 95% confidence". The exact formula is one line and should replace the rule of three for the small n a lab uses.

Strength: strong. The mathematics is exact and standard, and the paper is the usual citation for it. It assumes independent runs with a constant rate, which a lab must arrange (clean state per run).

### 4.2 Luo et al. (2014), An empirical analysis of flaky tests

Luo, Q., Hariri, F., Eloussi, L., and Marinov, D. (2014). An empirical analysis of flaky tests. Proceedings of FSE 2014.
URL: https://mir.cs.illinois.edu/marinov/publications/LuoETAL14FlakyTestsAnalysis.pdf

READ STATUS: partial. Read: abstract, introduction, table 1 with all findings and implications, the start of section 3.1.1, section 3.2, and the manifestation sections up to finding 5. Not read: the detailed fix sections and the related work.

What it found: the authors studied 201 commits that fix flaky tests in 51 open-source projects and classified the cause in 161. The top causes are not waiting properly for an asynchronous result (45%), concurrency (20%) and dependence on test order (12%). Most flaky tests (78%) were flaky from the day they were written. Almost all (96%) do not depend on the platform. Most of the waiting problems can be made to appear by adding a single delay. Order-dependent tests were mostly fixed by cleaning shared state between runs (74%). Rerunning a few times may not show a failure that has a low probability.

Where: table 1 (findings F.1 to F.12); section 3.1.1 (74 of 161); section 3.2 (126 of 161); section 4 opening paragraph on the limits of rerunning.

Rule for the skill: this is direct support for principle 7: wait until the components are ready, clean state per scenario, unique markers. The main cause of a false result in an automated test is a check that reads before the system has finished, which in a lab is a query before the refresh or a count before the events arrive. It also gives a cheap technique: to show a suspected timing cause, add one delay on purpose and see the symptom appear every time.

Strength: strong for the cause ranking (peer-reviewed, 201 commits, 51 projects). The sample is unit tests in Java projects, so the percentages will differ for a multi-container lab.

### 4.3 Alshammari et al. (2021), FlakeFlagger

Alshammari, A., Morris, C., Hilton, M., and Bell, J. (2021). FlakeFlagger: predicting flakiness without rerunning tests. Proceedings of ICSE 2021.
URL: https://www.jonbell.net/preprint/icse21-flakeflagger.pdf

READ STATUS: partial. Read: abstract, introduction, the motivating study (research question MQ1 and table I text), and the threats paragraph. Not read: the prediction model, which is not relevant here.

What it found: the authors ran the test suites of 24 projects 10,000 times each and found 811 flaky tests. Only about a quarter of them would have shown up in 10 reruns, about half in 100 and about two thirds in 1,000. More than a third failed 10 times or fewer in 10,000 runs. They state that even 10,000 reruns cannot guarantee that every flaky test was found.

Where: section II, paragraphs under "MQ1: Flaky failures by number of reruns", and table I.

Rule for the skill: this is the empirical side of the rule of three. "It passed 10 times" is weak evidence that an intermittent symptom is absent, and no fixed number is enough in general. The number of runs has to come from the rate the customer sees, and the report has to say which rates the lab could not have seen.

Strength: strong for the claim about rerun budgets (24 projects, 10,000 runs each, peer-reviewed at ICSE). The estimates for 10, 100 and 1,000 reruns assume independent failures, as the authors say.

### 4.4 Maricq et al. (2018), Taming performance variability

Maricq, A., Duplyakin, D., Jimenez, I., Maltzahn, C., Stutsman, R., and Ricci, R. (2018). Taming performance variability. Proceedings of OSDI 2018.
URL: https://www.usenix.org/system/files/osdi18-maricq.pdf

READ STATUS: partial. Read: abstract, introduction, section 2 (statistical background), the normality and stationarity findings, section 5 on the CONFIRM method, and the discussion around table 4. Not read: the hardware-by-hardware results.

What it found: about 900,000 measurements from 835 servers over 10 months. Most of the data is not normally distributed, so the authors use medians with nonparametric confidence intervals and recommend this unless normality is shown. The number of repetitions needed depends on how much the measurements vary and cannot be guessed: they estimate it by resampling pilot data until the interval is narrow enough. In one case, stopping at 10 measurements gave a median outside the interval obtained with the recommended 58 to 68.

Where: section 2 (nonparametric interval for the median); the boxed recommendation "use nonparametric confidence intervals"; section 5 "CONFIRM: how many measurements"; the paragraph after table 4.

Rule for the skill: applies when the lab question is quantitative (latency, throughput, time to recover). Use the median and the range, not the mean of three runs. Decide the number of runs from a pilot and state it. A single timing per arrangement is not a result.

Strength: strong. Very large dataset, public data and tools, peer-reviewed at OSDI. It is about hardware performance, so it informs performance labs and not yes-or-no symptoms.

---

## 5. Experimental design, controls and measurement bias

### 5.1 Mytkowicz et al. (2009), Producing wrong data without doing anything obviously wrong

Mytkowicz, T., Diwan, A., Hauswirth, M., and Sweeney, P. F. (2009). Producing wrong data without doing anything obviously wrong! Proceedings of ASPLOS 2009.
URL: https://users.cs.northwestern.edu/~robby/courses/322-2013-spring/mytkowicz-wrong-data.pdf

READ STATUS: partial. Read: abstract, introduction, the results on link order and environment size (sections 4 and 5), the literature survey (section 6), and section 7 on setup randomization and causal analysis. Not read: section 2 on origins, the methodology details, related work.

What it found: two details that nobody would think matter, the order of files given to the linker and the size of the UNIX environment variables, changed the measured benefit of a compiler optimization from a slowdown to a speedup (0.92 to 1.10 for one program). The effect was present on every processor and compiler tried and was not predictable. Of 133 papers in four selective conferences, none dealt with this bias adequately. Two remedies are given. Setup randomization: run in many varied setups and summarize the distribution. Causal analysis: intervene on the suspected cause and little else, measure, and confirm; the authors used it to check their own explanation and it rejected their first conclusion for one benchmark.

Where: section 4 (the 0.92 against 1.10 result and the perlbench example: an apparent 7% slowdown that was an 8% speedup); section 6 (133 papers, 88 with an evaluation section); section 7.1.2 (setup randomization) and the three steps intervene, measure, confirm.

Rule for the skill: two rules. First, an arrangement in a lab is one sample of many possible setups, so a difference between C0 and a scenario may come from something that changed by accident (start order, container age, cache state, a leftover index). Vary what should not matter, at least by recreating the stack and by changing the order of the scenarios, and see that the result holds. Second, the reversal step in principle 6 is the same thing as the paper's causal analysis, and the paper is explicit that it gives confidence and not a guarantee.

Strength: strong. Peer-reviewed at ASPLOS, shown on two processors, a simulator and two compilers, plus a survey of 133 papers. It is about performance measurement; the transfer to functional symptoms is by analogy.

### 5.2 Georges et al. (2007), Statistically rigorous Java performance evaluation

Georges, A., Buytaert, D., and Eeckhout, L. (2007). Statistically rigorous Java performance evaluation. Proceedings of OOPSLA 2007.
URL: https://dri.es/files/oopsla07-georges.pdf

READ STATUS: partial. Read: abstract, introduction with the motivating example and the list of contributions, the survey findings in section 2, and the start of section 3 (systematic against random errors, confidence intervals). Not read: the detailed statistics, the experimental setup and the full evaluation in section 6.

What it found: common ways of reporting Java performance, such as the best of 30 runs, can lead to a wrong conclusion about which of two alternatives is faster, because run-to-run variation from the JIT compiler, thread scheduling and garbage collection is ignored. Only 4 of the 50 papers surveyed reported confidence intervals. The authors separate startup from steady state and advise several VM invocations for each, with confidence intervals across them. They also note that statistics do not fix a systematic error in the setup.

Where: figure 1 and the text around it (best of 30 against 95% confidence intervals); the contributions list (the two procedures for startup and steady state); section 2 (4 out of 50); section 3 on systematic errors.

Rule for the skill: Elasticsearch and Logstash run on the JVM, so this applies directly to any lab that times something. Separate the warm-up from the measured period, restart the JVM between repetitions, and never report the best run. For a yes-or-no symptom it matters less, except for one point: a symptom that depends on JIT or GC timing will look intermittent.

Strength: strong. Peer-reviewed at OOPSLA and the standard reference for the topic. Read only in part here.

### 5.3 Kalibera and Jones (2013), Rigorous benchmarking in reasonable time

Kalibera, T., and Jones, R. (2013). Rigorous benchmarking in reasonable time. Proceedings of ISMM 2013, 63-74.
URL: https://kar.kent.ac.uk/33611/45/p63-kaliber.pdf

READ STATUS: partial. Read: abstract, introduction, the sections on levels of repetition, on independent and initialised state, and the boxed recommendations. Not read: the mathematical model for the optimal number of repetitions and the evaluation tables.

What it found: of 122 papers at major venues in 2011, 90 measured execution time and 71 gave no measure of variation at all. Repetition has levels (iterations inside one execution, executions, builds), and it must be done at least at the highest level that shows random variation, or the result is biased. Repeating measurements that are not independent gives wrong intervals. Results should be reported as an effect size with a confidence interval. A pilot run tells where the variation is, so that time is spent there.

Where: introduction (90 of 122 and 71); section on experiment levels ("repetition must be done at the highest level that has random variation"); section on independent state; the recommendation boxes.

Rule for the skill: the `repeat` helper must repeat at the right level. Sending the same event ten times into the same running stack repeats the lowest level only. If the variation comes from startup, enrollment or pipeline load, each repetition has to recreate that part. The skill should say which level each `repeat` covers.

Strength: strong for the principle (peer-reviewed, with a survey and a formal model). Read only in part.

### 5.4 van der Kouwe et al. (2018), Benchmarking crimes

van der Kouwe, E., Andriesse, D., Bos, H., Giuffrida, C., and Heiser, G. (2018). Benchmarking crimes: an emerging threat in systems security. arXiv:1801.02381.
URL: https://arxiv.org/pdf/1801.02381

READ STATUS: partial. Read: abstract, introduction, the definitions of the crimes in groups A, B, D and E, the method of the survey, and parts of the discussion. Not read: the per-paper results and most of the appendix.

What it found: a list of evaluation mistakes, checked against 50 defence papers from top security venues. Papers committed five of them on average and only one paper committed none. Two independent readers agreed on most classifications. Mistakes that matter for a lab: selective benchmarking (testing only the cases that favour the claim), no proper baseline (the baseline should be the original system with default settings), no indication of the significance of the data, parts of a solution not tested incrementally, and platform and version not specified.

Where: abstract (average of five, one clean paper); section II definitions A1 to A3, B4, D1, E1 and E4; survey method section (8 of 50 papers needed discussion between the readers).

Rule for the skill: supports C0 as an unmodified baseline and "one change at a time" (E4). It adds a check the skill does not have: scenarios must not be chosen to favour the leading hypothesis. For every hypothesis the plan should hold at least one scenario that could hurt it, and the report should list scenarios that were planned and then dropped.

Strength: moderate. A systematic survey with double coding, but the list of crimes started as one expert's checklist, the version read is a preprint, and the domain is performance overhead of security defences.

---

## 6. Configuration errors and misconfiguration diagnosis

### 6.1 Yin et al. (2011), Configuration errors in commercial and open source systems

Yin, Z., Ma, X., Zheng, J., Zhou, Y., Bairavasundaram, L. N., and Pasupathy, S. (2011). An empirical study on configuration errors in commercial and open source systems. Proceedings of SOSP 2011, 159-172.
URL: https://www.sigops.org/s/conferences/sosp/2011/current/2011-Cascais/printable/12-yin.pdf

READ STATUS: partial. Read: abstract, introduction, the summary table of findings, and the sections with findings 1.1 to 4. Not read: the sections on system reaction, causes over time and implications in detail.

What it found: 546 real misconfigurations, 309 from the support database of a commercial storage vendor and 237 from four open source systems. Configuration issues were about 27% of that vendor's support cases and the largest share (31%) of the high-severity ones. Parameter mistakes were 70.0% to 85.5% of the cases. Of those, 38.1% to 53.7% were illegal values that a checker could catch, and the rest were legal values that did not do what the user wanted. Between 12.2% and 29.7% were inconsistencies between two values, and 23.4% to 61.2% involved more than one parameter. Only 7.2% to 15.5% of the problems produced a message that pointed at the wrong setting. Between 21.7% and 57.3% involved configuration outside the system under study.

Where: abstract and the findings table in the introduction; findings 1.1 and 1.2; findings 2.1, 2.2, 3.1, 3.2 and 4; table 5 (number of parameters involved).

Rule for the skill: the fidelity diff is aimed at the right target, because most support problems of this kind are parameter problems and the system rarely says which one. Three things follow. The diff should cover values that are legal but unusual, not only invalid ones. It should look at pairs of related settings, because a large share of mistakes need two parameters, which is also a limit of bisecting one change at a time. And it should include what sits outside the product (OS, proxy, storage, DNS), which belongs under HC when the lab cannot copy it.

Strength: strong. Peer-reviewed at SOSP, 546 cases, and half of them come from a real support database, which is the same setting as this skill.

### 6.2 Xu et al. (2013), Do not blame users for misconfigurations

Xu, T., Zhang, J., Huang, P., Zheng, J., Sheng, T., Yuan, D., Zhou, Y., and Pasupathy, S. (2013). Do not blame users for misconfigurations. Proceedings of SOSP 2013.
URL: https://cseweb.ucsd.edu/~tixu/papers/sosp13.pdf

READ STATUS: partial. Read: abstract, introduction with the motivating examples, the overview of the tool, and the description of the injection testing. Not read: the inference algorithm and the evaluation tables.

What it found: many systems react badly to a wrong setting: they crash, hang or fail silently, with nothing that names the setting, so the symptom looks like a bug. The authors inferred the constraints of more than 2,500 parameters from source code, injected values that break them, and found 743 bad reactions in the systems tested, of which 364 were confirmed or fixed by the developers. Undocumented ranges were a common case.

Where: abstract (743 and 364); introduction examples (a crash with a segmentation fault that misled users, an undocumented range with silent misbehaviour); the section on injection testing.

Rule for the skill: a symptom that looks like a product bug (a crash, a hang, a silent drop) is still compatible with a configuration cause, so "bug" and "configuration" should both be on the hypothesis list until one is excluded. Reading the source code at the customer's version, which principle 1 already asks for, is the right way to find the real constraint on a setting. The negative check on C0 is the same idea as the paper's injection.

Strength: strong for the claim that bad reactions to wrong settings are common (peer-reviewed at SOSP, confirmed by developers). Read only in part.

### 6.3 Xu et al. (2015), Hey, you have given me too many knobs

Xu, T., Jin, L., Fan, X., Zhou, Y., Pasupathy, S., and Talwadker, R. (2015). Hey, you have given me too many knobs! Understanding and dealing with over-designed configuration in system software. Proceedings of ESEC/FSE 2015.
URL: https://cseweb.ucsd.edu/~tixu/papers/fse15.pdf

READ STATUS: partial. Read: the statements of findings 1 to 6 and the paragraphs around findings 1 and 3. Not read: the method, the datasets in detail and the proposed simplification.

What it found: in the systems studied, only 6.1% to 16.7% of the parameters were set by a majority of users. A large share of configuration issues (up to 48.5%) were users who could not find or set the right parameter, and up to 53.3% of configuration errors came from leaving a default in place where it was wrong.

Where: finding 1(a); finding 3 and the two facts listed under it.

Rule for the skill: a default value is not a safe value. The fidelity table should show the settings the customer left at default when the case is about them, and should not hide a row only because customer and lab are both at default. It also means the diff can be kept short: few parameters are ever changed, so the non-default ones deserve the attention.

Strength: moderate here. A peer-reviewed study with real user settings from a commercial vendor, but only the findings were read, not the method.

---

## 7. Production failures in distributed systems

### 7.1 Yuan et al. (2014), Simple testing can prevent most critical failures

Yuan, D., Luo, Y., Zhuang, X., Rodrigues, G. R., Zhao, X., Zhang, Y., Jain, P. U., and Stumm, M. (2014). Simple testing can prevent most critical failures: an analysis of production failures in distributed data-intensive systems. Proceedings of OSDI 2014, 249-265.
URL: https://www.usenix.org/system/files/conference/osdi14/osdi14-paper-yuan.pdf

READ STATUS: full text read.

What it found: 198 randomly sampled failures reported by users of Cassandra, HBase, HDFS, MapReduce and Redis; 73 were reproduced by hand. A failure needed more than one input event in 77% of the cases, at most three in 90%, and the order of the events mattered in 88% of the multi-event cases. Nearly all (98%) appear on three nodes or fewer, and 84% on two. 74% are deterministic once the right sequence is given, and 77% can be reproduced by a unit test. In 76% the system prints an error message about the failure, and in 84% all the triggering events are in the log, but the logs are noisy (a median of 824 messages per failure). Of the catastrophic failures, 92% came from wrong handling of an error that the software had already signalled. None of the failures needed specific data values, only the sequence of events.

Where: finding 1 and table 3 (p. 252); finding 2 (p. 252); finding 3 and table 5 (p. 253); findings 4 and 5, tables 6 and 7 (p. 253); findings 6, 7 and 8 (p. 254); finding 9 and table 8 (p. 255); finding 10 and figure 5 (p. 256). Limits of the study in section 2.

Rule for the skill: this is the strongest support for the whole idea that a small local lab can reproduce a production problem, and for the default of one to three nodes. It also corrects three points. A quarter of failures are not deterministic, so determinism has to be shown and not assumed. Most failures need two or three events in a given order, so "one change at a time" will miss causes that need a sequence, and the scenario plan must allow ordered sequences. The customer's log usually holds the triggering events and an explicit error, so the reading step should extract the event sequence from the log before any hypothesis is written. For outages, look at what the component did after the first error it logged.

Strength: strong. Peer-reviewed at OSDI, random sample, two inspectors per case, 73 manual reproductions, and the systems are close relatives of Elasticsearch. The sample is bug tracker tickets, so configuration mistakes are under-represented, as the authors say.

### 7.2 Leesatapornwongsa et al. (2016), TaxDC

Leesatapornwongsa, T., Lukman, J. F., Lu, S., and Gunawi, H. S. (2016). TaxDC: a taxonomy of non-deterministic concurrency bugs in datacenter distributed systems. Proceedings of ASPLOS 2016.
URL: https://ucare.cs.uchicago.edu/pdf/asplos16-TaxDC.pdf

READ STATUS: partial. Read: abstract, introduction with the summary of findings, and the statements of findings 1 to 6 with the text around findings 1 to 4. Not read: the per-bug examples, the fix analysis in detail, the lessons section in full.

What it found: 104 distributed concurrency bugs from Cassandra, HBase, Hadoop MapReduce and ZooKeeper. They are triggered mostly by a message that arrives at the wrong moment (64%) and otherwise by a crash or reboot at the wrong moment. 63% need a hardware fault to appear, and many need several protocols to be active. The timing condition itself is small: one to three messages, nodes and protocols in more than 90% of cases, and one untimely event in 92%. 47% lead to a silent failure with no error, which makes them hard to debug and to reproduce.

Where: summary bullets in the introduction; finding 1 and table 2; finding 2 and figure 3b; finding 3 and figures 3h to 3k; finding 4.

Rule for the skill: when a symptom is intermittent in a distributed setup, the first suspects are timing between components and a fault (node restart, network cut) during an operation. A lab for such a case should inject the fault on purpose at the suspected moment and not wait for it to happen. Because nearly half of these bugs are silent, "no error in the log" does not exclude this class.

Strength: strong for the taxonomy (peer-reviewed at ASPLOS, 104 bugs studied in depth). The bugs are a selected class, so the percentages do not describe support cases in general.

### 7.3 Gunawi et al. (2016), Why does the cloud stop computing?

Gunawi, H. S., Hao, M., Suminto, R. O., Laksono, A., Satria, A. D., Adityatama, J., and Eliazar, K. J. (2016). Why does the cloud stop computing? Lessons from hundreds of service outages. Proceedings of SoCC 2016.
URL: https://ucare.cs.uchicago.edu/pdf/socc16-cos.pdf

READ STATUS: partial. Read: abstract, introduction, method and dataset description, and the opening of section 5 on root causes. Not read: the per-cause sections and the impact and fix analysis.

What it found: 597 unplanned outages of 32 popular internet services between 2009 and 2015, taken from 1,247 news reports and public post-mortems. In 355 of the 597 the root cause was not reported. Among those with a reported cause, upgrades, network problems and bugs were the three most common, and every cause kept happening in almost every year. The authors note that causes are often described vaguely: "a configuration problem" can mean a bug that corrupted the configuration or an operator who set it wrong.

Where: abstract and section 2 (597 outages, 1,247 links); section 5, paragraph "By count" (355 unknown; upgrade, network, bugs).

Rule for the skill: two small points. "What changed" is the first question for the reading step, because upgrade is the most common known cause. And a cause stated in a case or a post-mortem in general words is not yet a hypothesis the lab can test; it has to be split into its concrete readings, as principle 2 asks.

Strength: moderate. Peer-reviewed and large, but built from public reports where more than half give no cause, so the ranking of causes is the ranking of what companies chose to publish.

---

## Not read in full

These are not used for any recommendation.

### Eypasch et al. (1995)

Eypasch, E., Lefering, R., Kum, C. K., and Troidl, H. (1995). Probability of adverse events that have not yet occurred: a statistical reminder. BMJ, 311(7005), 619-620.
URL: https://pmc.ncbi.nlm.nih.gov/articles/PMC2550668/

READ STATUS: abstract only. The PubMed Central page gives the abstract and scanned page images; the scanned text was not read.

The abstract restates Hanley's rule (upper 95% limit = 3/n for n above 30) for surgeons who report zero complications. It adds nothing beyond entry 4.1.

---

## (a) Recommended changes to the skill, ranked

1. **Replace "about 10 runs" with a rule that states what the runs can and cannot show.** Effort: small.
   For any result of the form "0 of n", write the upper limit 1 - 0.05^(1/n) next to it (0 of 10 leaves up to 26%, 0 of 30 up to 10%). Choose n from the rate the customer reports: to have a 95% chance of seeing at least one occurrence of a symptom with rate p, n must be at least ln(0.05) / ln(1 - p), which is 9 runs for 30%, 14 for 20%, 29 for 10% and 59 for 5%. When that n is not affordable, say so under "what the lab does not prove". A helper in the runner can print both numbers.
   Backed by: Hanley and Lippman-Hand 1983 (4.1), Alshammari et al. 2021 (4.3), Luo et al. 2014 (4.2), Maricq et al. 2018 (4.4).
   Note, computed for this file and not taken from a paper: with 10 runs per arm and a clean control, Fisher's exact test (two-sided) only reaches p below 0.05 from 5 of 10 upward (0 of 10 against 4 of 10 gives p = 0.087; against 5 of 10, p = 0.033; against 6 of 10, the example in the runner's docstring, p = 0.011). Ten runs per arm can only separate large differences in rate.

2. **Show determinism before using the deterministic shortcut, and replicate the reversal.** Effort: small.
   Principle 10 lets "symptom plus reversal" stand as fact for deterministic behaviour, but nothing in the workflow establishes that the behaviour is deterministic. Require the symptom scenario and C0 to be run at least three times each from a clean state, with the same outcome every time, before the word "deterministic" is used, and report it as "n of n". Run the reversal cycle twice (with, without, with, without), so that one coincidence cannot produce the pattern.
   Backed by: Yuan et al. 2014, finding 4 (7.1); Leesatapornwongsa et al. 2016 (7.2); Luo et al. 2014 (4.2); Mytkowicz et al. 2009 on causal analysis giving confidence and not a guarantee (5.1). The number three and the double cycle are a judgment call that follows from these papers; none of them prescribes those numbers.

3. **Ask for the four fields that block reproduction, and treat "did not reproduce" as "information missing" first.** Effort: small.
   The gap list in `reading.md` should always state: exact version of each component, the trigger and its order of events (taken from the customer's logs when possible), non-default and cross-component configuration, and platform. Add to principle 12: when the symptom does not reproduce, the result is inconclusive for every hypothesis until HC has been checked with the customer.
   Backed by: Mu et al. 2018 (3.2); Yuan et al. 2014, findings 6 and 7 (7.1); Yin et al. 2011 (6.1).

4. **Feed step 1 into the hypothesis list, and say that the true cause may not be on it.** Effort: small.
   Each hit in `lab-index.jsonl`, `elastic-gotchas.md` and the KB search becomes a candidate hypothesis with its own test, written before the lab is built. Each hypothesis must name a mechanism that can be checked. In the report, a hypothesis that survives because its rivals were refuted is worded as "the only one of those tested that fits", unless its own prediction was confirmed with reversal.
   Backed by: Alaboudi and LaToza 2020 (2.1); Parnin and Orso 2011 (2.2); Nickerson 1998 (1.2); Platt 1964 (1.1).

5. **Vary what should not matter, and repeat at the right level.** Effort: large.
   Record the setup with each run (image digest, architecture, JVM and heap, start order, whether the stack was fresh or reused). Run scenarios in a different order on replication instead of always C0 first. For at least one replication of the key scenario, recreate the stack instead of reusing it. Make `repeat` state which level it repeats (event, pipeline reload, container restart, full recreate), and repeat at the highest level where variation is expected.
   Backed by: Mytkowicz et al. 2009 (5.1); Kalibera and Jones 2013 (5.3); Georges et al. 2007 (5.2); van der Kouwe et al. 2018 (5.4).

6. **Bring `bisect_changes` closer to delta debugging, and allow ordered sequences as a scenario.** Effort: large.
   Add an "unresolved" outcome so that a lab error inside the bisection is not read as "symptom absent". When neither half reproduces, continue with smaller subsets and their complements instead of returning None. State the monotonicity assumption in the docstring and check it once (all changes applied must still show the symptom at the end). In the plan check, accept a scenario whose single change is an ordered sequence of two or three events, since most production failures need that.
   Backed by: Zeller and Hildebrandt 2002 (3.1); Yuan et al. 2014, findings 1 and 2 (7.1); Yin et al. 2011 on multi-parameter mistakes (6.1).

7. **Record deviations with a reason, and label explanations made after the fact.** Effort: small.
   Today the runner flags a prediction edited after its scenario ran. Keep the flag, and add a deviations list in `results/state.json` (what changed, when, why), shown in the report. Any explanation written after seeing a result gets the label "not tested" until a new scenario with its own prior prediction tests it. Also list scenarios that were planned and dropped, so that the plan cannot drift toward the leading hypothesis.
   Backed by: Nosek et al. 2018 (1.3); van der Kouwe et al. 2018 on selective evaluation (5.4); Nickerson 1998 (1.2).

8. **Sharpen the fidelity diff and add fault injection for intermittent distributed symptoms.** Effort: small for the diff, large for injection helpers.
   In the "Customer vs lab" table, give priority to non-default values, to pairs of related settings, to settings that live outside the product, and to defaults the customer kept when the case is about them. For symptoms that come and go in a multi-node setup, plan a scenario that injects a restart, a network cut or a deliberate delay at the suspected moment, instead of waiting for the timing to occur.
   Backed by: Yin et al. 2011 (6.1); Xu et al. 2015 (6.3); Xu et al. 2013 (6.2); Leesatapornwongsa et al. 2016 (7.2); Luo et al. 2014, implications I.4 and I.5 (4.2).

---

## (b) Claims in the skill that the literature does not support, or that are practitioner folklore

- **"A lab with the real components in the customer's versions settles the question."** Too strong. Mytkowicz et al. show that details nobody controls can flip a result, and Mu et al. show that reproduction usually fails for lack of information about the original setup. Real components and versions are necessary; the skill's own HC hypothesis already admits they are not sufficient. Better wording: such a lab "removes the largest known source of misleading results".

- **"Compare rates over about 10 runs per arrangement."** Not supported. Ten clean runs are compatible with a rate of up to 26% (Hanley and Lippman-Hand, table 2), and only about a quarter of the flaky tests found in 10,000 runs appear within 10 (Alshammari et al.). No paper read here gives 10 as an adequate number. See recommendation 1.

- **"For deterministic behavior, the symptom plus its reversal is enough."** The logic of the reversal is sound and matches the causal analysis of Mytkowicz et al. That it is enough after a single cycle is an assumption. About a quarter of real failures in distributed systems are not deterministic (Yuan et al., table 6), and the skill has no step that shows which kind it has.

- **"Reproduced N times" counts as strong from N = 2.** The runner treats two valid runs with the same outcome as strong evidence. No source read here supports two as a threshold. It is a convention.

- **"One change at a time" as a general rule.** It is a sound default for attributing a cause, and van der Kouwe et al. list the lack of incremental testing as a mistake. But 77% of the failures in Yuan et al. need more than one event, with order mattering in 88% of those, and a large share of the parameter mistakes in Yin et al. involve several parameters. Testing single changes alone will miss these. The skill mentions testing pairs only as a fallback of the bisection.

- **"Two to four" hypotheses.** The range is a convention. The only number found is descriptive: developers produced a median of two, and most were wrong (Alaboudi and LaToza). Nothing shows that two to four is the right amount.

- **Strong inference makes progress faster.** This is Platt's argument from chosen examples and has never been measured in the sources read here. The parts of the method that do have evidence are narrower: considering alternatives reduces overconfidence somewhat (Nickerson), a correct hypothesis early predicts success, and being handed candidate hypotheses helps (Alaboudi and LaToza). No study read here tests whether writing several hypotheses and refutation criteria first makes troubleshooting faster or more accurate.

- **A timestamp in `results/state.json` as pre-registration.** Nosek et al. describe registration in an independent registry that preserves the plan. A local file that the same agent can rewrite is weaker. The skill is honest that it goes no further; the report should not describe the predictions as "pre-registered".

- **HL ("the lab is wrong") and invalid runs as an answer to the Duhem-Quine problem.** The practice is reasonable and close to the "unresolved" outcome in Zeller and Hildebrandt and to the systematic-error warning in Georges et al. But no primary source on the Duhem-Quine thesis was read, so that label is unverified here.

- **The model split in the Cost section.** No literature was looked for or found. SKILL.md already says it is not proven.

What the literature does support well: competing hypotheses and scenarios that discriminate (Platt, Nickerson, Nosek); predictions written before the run (Nosek); an unmodified control (van der Kouwe); clean state, waiting for readiness and unique markers (Luo); small labs of one to three nodes (Yuan); the fidelity diff on configuration (Yin, Xu); reading the source at the customer's version (Xu 2013); and reading the customer's logs for the trigger sequence (Yuan).

---

## (c) What could not be accessed

- **Google Scholar.** Blocked by a captcha on the first request, through two different clients. Not retried. No Scholar ranking or citation count was used.
- **Simmons, Nelson and Simonsohn (2011), False-positive psychology, Psychological Science 22(11).** The publisher (SAGE) returned HTTP 403, SSRN returned 403, three university mirrors returned 404 or did not resolve, the Semantic Scholar API reports the open-access status as closed, and the Wayback Machine has a copy but could not be reached from this machine (connection timeout, and the fetch tool refuses that host). The PubMed page returned an empty response. Not even the abstract was opened, so the paper is not cited as a source anywhere above. Nosek et al. 2018 was read in its place for the same topic.
- **Joorabchi, Mirzaaghaei and Mesbah (2014), Works for me! Characterizing non-reproducible bug reports, MSR 2014.** Author URLs returned 404 or an HTML page, and the Wayback copy could not be reached. Not read. Mu et al. 2018 covers reproduction failure with a different dataset.
- **Zeller, Why Programs Fail (book).** Not open access. The delta debugging paper (3.1) was read instead. The book's description of "scientific debugging" is therefore not verified here.
- **Popper, Duhem, Quine, Chamberlin and Wason in the original.** Not fetched. They appear above only as reported by Platt and Nickerson.
- **A better statistical treatment than the rule of three** (for example Brown, Cai and DasGupta 2001 on binomial intervals): the Project Euclid PDF link returned an HTML page and was not pursued. The exact formula in Hanley and Lippman-Hand is enough for the zero-event case; intervals for non-zero counts (for example 3 of 10) are not covered by anything read here.
- **Partial reads.** Sixteen papers were read in the sections named in each entry and not start to end. Any claim taken from them is limited to those sections.
