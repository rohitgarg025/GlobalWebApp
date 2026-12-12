"""The contract fields read from every document: name, label, instruction and allowed answers.

Kept in step with the private RAG service (extractor.py), so both engines answer the same questions and
return the same field names. Instructions give no example values on purpose: the model must answer from
the document only.
"""

FIELDS = [{'name': 'document_reference',
  'label': 'Document / Order / Agreement Number',
  'instruction': "Copy the document's own reference number (work order / purchase order / agreement number) "
                 'exactly as written. If the document has no such number, answer Not found.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'document_date',
  'label': 'Document Date',
  'instruction': 'Copy the date on which the document was issued or executed, exactly as written. Ignore '
                 'blank date placeholders and dates of other events.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'contractor_name',
  'label': 'Contractor / Supplier / Vendor Name',
  'instruction': 'Extract the legal name of the contractor, supplier or vendor that receives the order or '
                 'performs the work (not the client / employer / buyer).',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'project_name',
  'label': 'Project Name',
  'instruction': "Give the project name in this form: the project's name exactly as written, then ' - ', "
                 'then the kind of project being developed exactly as the document describes it where the '
                 'name is introduced (the kind of building or complex - not the type of work or the contract '
                 'package), then the city in brackets.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'client_name',
  'label': 'Client / Owner / Developer Name',
  'instruction': 'Extract the legal name of the Client / Employer / Owner company that awards the work.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'site_location',
  'label': 'Site / Project Location',
  'instruction': 'Copy the complete address of the construction site exactly as written: every part given '
                 '(landmark, locality, road, village, city, state). Never shorten it to the city alone and '
                 "never add words such as 'Site located at'. Never answer with the registered or office "
                 'address of a party (client, contractor, consultant): only the place where the construction '
                 'work is carried out.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'contract_type',
  'label': 'Contract Type / Pricing Model',
  'instruction': "Classify how the contract is priced. 'Unit rate' = an agreed rate per unit of measured "
                 "work, final amount depends on measured quantity. 'Lump sum' = one fixed total price for "
                 "the whole work. 'Item rate' = separate rates for each BOQ item. 'Turnkey' = single-point "
                 "design-and-build responsibility for a fixed price. 'Cost plus' = actual cost plus a fee. "
                 'Quote the clause that states the rate or price basis.',
  'type': 'interpretation',
  'allowed_values': ['Unit rate', 'Lump sum', 'Item rate', 'Turnkey', 'Cost plus', 'Other']},
 {'name': 'contract_price',
  'label': 'Total Contract / Order Price or Client Rate',
  'instruction': 'Extract the agreed contract price: the total contract/order value if stated, otherwise the '
                 'agreed rate with its unit, its measurement basis, and whether GST is extra.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'global_scope_of_work',
  'label': 'Global Scope of Work',
  'instruction': 'List EVERY main work item of the scope-of-work clause and its numbered sub-clauses, one '
                 "short name per item in the document's own words, keeping concrete grades or other "
                 'specification numbers that are part of the item. Do not stop after the first item and do '
                 'not add works that are not in the excerpts. List every item; do not stop after the first.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'completion_period',
  'label': 'Time of Completion & Grace Period',
  'instruction': 'Extract the completion duration, what it is counted from, and any grace period or '
                 'block-wise durations if stated.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'payment_terms',
  'label': 'RA Bill / Milestone Payment Terms',
  'instruction': 'Summarize how payments are made: stage-wise / milestone / running-bill basis, the schedule '
                 'referred to, the time allowed to certify a bill, the time allowed to pay after '
                 'certification, and any statement on interest. Do NOT answer with the advance payment.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'mobilization_advance',
  'label': 'Mobilization Advance & Recovery',
  'instruction': 'Extract the mobilisation / advance amount or percentage, whether it is interest-free, any '
                 'bank guarantee condition, and how it is recovered.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'retention_and_security',
  'label': 'Retention Money / Security Deposit',
  'instruction': 'Extract the retention / security deposit percentage, how it is deducted, whether a bank '
                 'guarantee can replace it, and how it is released: list EVERY release instalment with its '
                 'share and the event or period it is tied to.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'performance_bg',
  'label': 'Performance Bank Guarantee (PBG)',
  'instruction': 'Extract the performance bank guarantee / performance security: percentage or amount, the '
                 'deadline for submitting it (how many days, counted from which event), and its validity. '
                 'Only a clause that names a PERFORMANCE guarantee or performance security counts; a '
                 'mobilisation-advance guarantee, a security deposit / retention, or a statement about '
                 'interest is NOT a performance guarantee. If no such clause is in the excerpts, answer Not '
                 'found.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'liquidated_damages',
  'label': 'Liquidated Damages / Delay Penalty',
  'instruction': 'Extract the liquidated damages rate (per week or per day, and on what value) and the '
                 'maximum cap.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'defect_liability_period',
  'label': 'Defect Liability Period (General & Latent)',
  'instruction': 'Extract the defect liability period (its length and what it runs from) and any separate '
                 'structural / latent defect warranty period. Cover each of these parts, each starting with '
                 'its label: [General DLP] The general defect liability period: its length and the event it '
                 "runs from (including any 'whichever is later' condition). [Structural warranty] Any "
                 'separate structural stability / structural soundness / latent defect warranty period given '
                 'to the Contractor, with its length. If none, Not found.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'water_responsibility',
  'label': 'Water Arrangement Responsibility',
  'instruction': 'Determine which party must arrange the construction water (its source, supply, testing or '
                 'cost). The party that has to arrange, propose, test or pay is responsible; a party that '
                 'only approves or is consulted is NOT. If no excerpt says who arranges or pays for '
                 'construction water, answer Not found.',
  'type': 'interpretation',
  'allowed_values': ['Client', 'Contractor', 'Shared', 'Not specified']},
 {'name': 'electricity_and_dg_responsibility',
  'label': 'Electricity & DG Set Responsibility',
  'instruction': 'In one short sentence, state: which party arranges the construction power supply (and at '
                 'what point, if stated), which party pays for the power consumed, and which party provides '
                 'the DG set / diesel. Answer only if an excerpt explicitly says which party arranges or '
                 'pays for construction power or the DG set. A mention of electrical work, an electrical '
                 'room, pumps or an excluded item does NOT answer this field: then answer Not found.',
  'type': 'interpretation',
  'allowed_values': None},
 {'name': 'labour_responsibility',
  'label': 'Labour Camp, Space & Compliance Responsibility',
  'instruction': 'Determine whether the Contractor or the Client/Employer is responsible for labour: '
                 'employing workmen, wages, accommodation/camp and statutory compliance.',
  'type': 'interpretation',
  'allowed_values': ['Client', 'Contractor', 'Not specified']},
 {'name': 'taxes_and_duties',
  'label': 'Taxes, GST & Labour Cess',
  'instruction': 'Extract how GST, TDS, labour cess and other statutory taxes are treated: whether the rate '
                 'is exclusive or inclusive of GST, which party bears each tax, and which are deducted from '
                 'bills. Cover each of these parts, each starting with its label: [GST] GST: is it extra '
                 'over the agreed rate or included in it, and which party bears it? [TDS] Tax deducted at '
                 "source (TDS / income-tax deduction) from the Contractor's payments. [Labour cess] Labour "
                 "cess / building and other construction workers' welfare cess: deducted from bills or borne "
                 'by whom? [ESI/EPF] ESI / EPF and other statutory labour contributions: which party bears '
                 'them?',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'extra_items_markup',
  'label': 'Extra Items Valuation & Markup',
  'instruction': 'Extract how the rate for extra, additional or non-agreed items is determined, including '
                 'any overhead / profit percentage and the order of rate references.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'basic_rates',
  'label': 'Basic Rates (Steel, Cement, etc.)',
  'instruction': 'List EVERY base/basic material rate stated (each cement grade separately, reinforcement '
                 'steel, and any other material given a base rate), each with its rate, unit, whether GST is '
                 'included, and its no-variation band if stated. Do not stop after the first material.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'excavation_rate',
  'label': 'Excavation Rate',
  'instruction': 'State how excavation is priced. If a separate excavation rate is given, extract it. If '
                 "excavation is part of the all-inclusive agreed rate, answer 'Included in agreed rate' and "
                 'add that rate if visible in the excerpts. Mention if rock excavation is treated '
                 'separately. Cover each of these parts, each starting with its label: [Inclusion] Is '
                 'ordinary excavation covered by the agreed rate? It is covered when it is part of the scope '
                 'of work and is not listed among the excluded items; only a specific exclusion or a '
                 "separate rate for it means it is priced separately. Answer 'Included in agreed rate' or "
                 "'Priced separately'. A separately treated special case (for example a harder or extra "
                 'variety of the work) does not make the ordinary work separate. [Agreed rate] The agreed '
                 'rate of the contract: the amount with its currency, unit and measurement basis, exactly as '
                 'written. [Stage rate] Any stage-wise payment rate or separate rate stated for excavation, '
                 'with its unit. [Rock excavation] How rock / hard-strata excavation is treated (included, '
                 'excluded, separate rate). [BOQ rate] The bill-of-quantities / rate-schedule rate for '
                 'ordinary excavation: every depth band or item with its rate and unit, numbers copied '
                 'exactly. A rate per square foot of built-up area, an overall agreed rate or a stage '
                 'payment does NOT count. If the excerpts contain no such itemised rate, answer Not found.',
  'type': 'direct',
  'allowed_values': None},
 {'name': 'rcc_rate',
  'label': 'RCC Rate',
  'instruction': 'State how RCC work is priced. If a separate RCC rate is given, extract it. If RCC is part '
                 "of the all-inclusive agreed rate, answer 'Included in agreed rate' and add that rate if "
                 'visible, plus the concrete grades named. Cover each of these parts, each starting with its '
                 'label: [Inclusion] Is ordinary RCC work covered by the agreed rate? It is covered when it '
                 'is part of the scope of work and is not listed among the excluded items; only a specific '
                 "exclusion or a separate rate for it means it is priced separately. Answer 'Included in "
                 "agreed rate' or 'Priced separately'. A separately treated special case (for example a "
                 'harder or extra variety of the work) does not make the ordinary work separate. [Agreed '
                 'rate] The agreed rate of the contract: the amount with its currency, unit and measurement '
                 'basis, exactly as written. [Concrete grades] The concrete grades specified for the RCC '
                 'work. [BOQ rate] The bill-of-quantities / rate-schedule rates for reinforced cement '
                 'concrete: each item with its concrete grade, rate and unit, numbers copied exactly. A rate '
                 'per square foot of built-up area, an overall agreed rate or a stage payment does NOT '
                 'count. If the excerpts contain no such itemised rate, answer Not found.',
  'type': 'direct',
  'allowed_values': None}]

FIELD_NAMES = [f["name"] for f in FIELDS]
LABELS = {f["name"]: f["label"] for f in FIELDS}
