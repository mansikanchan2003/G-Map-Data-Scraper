"""
The Kiosk Application Form's own labels, as its admin dashboard shows them (11 Dec 2026).

Copied from the form's code (Desktop/eko-kiosk-website/application-form, commit bd8226d):
frontend/components/admin/AdminBadges.tsx (stages, verdicts, flags, sources),
frontend/app/admin/page.tsx (activity, column names), frontend/lib/types.ts (documents)
and backend/lib/qualification.js getAllQuestionsForAdmin() (questions and answers).
If the form renames one, change it here too; an unknown value is shown as it comes.
"""

# getStage() in AdminBadges.tsx; the Leads API sends the label itself.
STAGES = ["Qualifying", "Not pursuing", "Ready to submit", "Needs documents", "Submitted"]

VERDICTS = {
    "STRONGLY_QUALIFIED": "Strongly qualified",
    "QUALIFIED": "Qualified",
    "NOT_QUALIFIED": "Not qualified",
    "NOT_RELEVANT": "Not relevant",
    "": "Not yet",
}

FLAGS = {
    "education": "12th pass only",
    "record": "unclear financial/legal record",
    "residency": "recently moved to the area",
    "space": "space in an average location",
    "digital": "smartphone-only digital comfort",
    "age": "borderline age",
}

ACTIVITY = {
    "started": "Started application — Mobile",
    "returned": "Returned to the application",
    "aadhaar_verified": "Verified Aadhaar — Aadhaar step",
    "pan_verified": "Verified PAN — PAN step",
    "document_uploaded": "Uploaded document — Documents step",
    "document_removed": "Removed document — Documents step",
    "draft_saved": "Saved details — Location/Shop step",
    "field_changed": "Field changed",
    "qualified": "Completed qualification questionnaire",
    "submitted": "Submitted application — Review step",
    "campaign_attached": "Arrived via campaign link",
    "viewed_step": "Viewed step",
    "admin_edited": "Edited by an admin",
}

DOCUMENTS = {
    "pan": "PAN Card (Self Attested)",
    "aadhaar": "Aadhaar Card (Self Attested)",
    "photo": "Passport Size Photo",
    "cibil": "Full CIBIL Report",
    "policeVerification": "Police Verification Certificate (valid) / Application Receipt (Self Attested)",
    "voterOrLicence": "Voter Card / Driving Licence",
    "iibfCertificate": "IIBF Certificate (if available)",
    "educationClass12": "Education Certificate — Class XII (Self Attested)",
    "bankStatement": "SBI Savings/Current Account Statement or Passbook copy (Self Attested)",
    "educationAbove12": "Education Certificate — Above Class XII (Self Attested)",
}

# partner_bank: the Leads API sends "sbi" unless the record says otherwise.
BANKS = {"sbi": "SBI", "esaf": "ESAF"}

# Every applicant column, in the order the details show them, with the dashboard's
# name for it where it has one. A column not listed here is shown under its own name.
FIELDS = [
    ("first_name", "First name"), ("last_name", "Last name"), ("mobile", "Mobile"),
    ("mobile_verified", "Mobile verified"), ("whatsapp", "WhatsApp"), ("email", "Email"),
    ("gender", "Gender"), ("dob", "Date of birth"),
    ("pincode", "PIN code"), ("area", "Area"), ("city", "City"), ("district", "District"), ("state", "State"),
    ("home_address", "Home address"), ("shop_address", "Shop address"), ("shop_type", "Shop type"),
    ("partner_bank", "Bank"), ("sbi_account", "SBI account"), ("nearest_branch", "Nearest branch"), ("ifsc_code", "IFSC code"),
    ("pan", "PAN"), ("pan_verified", "PAN verified"), ("aadhaar_verified", "Aadhaar verified"),
    ("aadhaar_masked_uid", "Aadhaar (masked)"),
    ("qualification_verdict", "Qualification"), ("qualification_ko_failed", "Knocked out on"),
    ("qualification_ko_flags", "Flagged on"), ("qualification_score", "Score"), ("qualification_max_score", "Out of"),
    ("pincode_matched", "Pincode matched"), ("pincode_area", "Pincode area"), ("pincode_qualification", "Pincode qualification"),
    ("stage", "Stage"), ("utm_source", "UTM source"), ("utm_medium", "UTM medium"), ("utm_campaign", "UTM campaign"),
    ("fbclid", "Facebook click id"), ("landing_path", "Landing page"),
    ("source_ao", "Campaign AO"), ("source_district", "Campaign district"), ("source_tehsil", "Campaign tehsil"),
    ("source_village", "Campaign village"), ("campaign_village_id", "Campaign village id"),
    ("document_count", "Docs"), ("visit_count", "Visits"),
    ("created_at", "Started"), ("submitted_at", "Submitted"), ("updated_at", "Updated"), ("changed_at", "Last change"),
    ("id", "Kiosk form id"),
]

# Qualification questions: id -> the question and its answers' labels.
QUESTIONS = {'gender': {'text': 'Gender', 'options': {'female': 'Female', 'male': 'Male', 'other': 'Others'}},
 'education': {'text': 'What is your highest education qualification?',
               'options': {'12th': '12th pass',
                           'graduate': 'Graduate',
                           'postgraduate': 'Post-graduate and above'}},
 'record': {'text': 'Do you or your family currently have any bank loan default or pending court case?',
            'options': {'clean': 'No, clean record',
                        'unsure': 'Not sure, would need to check',
                        'default_or_case': "Yes, there's a default or pending case"}},
 'residency': {'text': 'How long have you lived in the area where you want to open your service point?',
               'options': {'2plus_years': '2+ years',
                           'recent': 'Recently moved here',
                           'not_local': "I don't live in this area"}},
 'space': {'text': 'Do you have 100–150 sq ft of space in a busy, visible location — owned or rented?',
           'options': {'good_location': 'Yes, in a good location',
                       'poor_location': 'I have space, but the location is average',
                       'no_space': 'No space available'}},
 'digital': {'text': 'How comfortable are you with a smartphone and a laptop/computer?',
             'options': {'both': 'Comfortable with both',
                         'smartphone_only': 'Only comfortable with a smartphone',
                         'neither': 'Not comfortable with either'}},
 'investment': {'text': 'Are you able to invest a minimum of ₹5,00,000 to set up and run your Kiosk '
                        '(Customer Service Point)?',
                'options': {'yes': 'Yes', 'no': 'No'}},
 'franchise_background': {'text': 'Do you have Franchise Background?', 'options': {'yes': 'Yes', 'no': 'No'}},
 'family_business': {'text': 'Does anyone in your family run, or has run, a business — a shop, service '
                             'centre, distribution business, anything?',
                     'options': {'franchise': 'Yes, a branded/franchise-type business (pharmacy, food '
                                              'outlet, petrol pump, courier chain...)',
                                 'general': 'Yes, a general family business (kirana, hardware, cloth...)',
                                 'salaried': 'No business, but a senior family member has a salaried job in '
                                             'an organised company',
                                 'none': 'No business background'}},
 'community': {'text': 'How many families in your neighbourhood know you well enough to come to you for help '
                       'or advice?',
               'options': {'200plus': '200+ families',
                           '100_200': '100–200 families',
                           '50_100': '50–100 families',
                           'limited': 'Very few'}},
 'compliance': {'text': 'Have you ever kept business records — accounts, customer files, daily transaction '
                        'logs?',
                'options': {'formal': 'Yes, formal compliance records (pharmacy, franchise, financial '
                                      'services...)',
                            'accounts': 'Yes, general business accounts or registers',
                            'household': 'Only careful household budgeting',
                            'none': 'No record-keeping experience'}},
 'service': {'text': 'Do you understand what your neighbours actually need — pension, savings, insurance, '
                     'government schemes?',
             'options': {'specific': 'Yes, I know specific families and their needs',
                         'general': "I'm generally aware of what the community needs",
                         'concept': "I understand the idea, but haven't thought about specifics",
                         'transactional': 'I think of it mainly as a transaction, not a relationship'}},
 'brand_exposure': {'text': 'Has anyone close to you run a well-known branded business — a pharmacy chain, '
                            'food outlet, petrol pump, training centre, courier franchise?',
                    'options': {'immediate': 'Yes, my immediate family',
                                'extended': "Yes, extended family, or I've worked at one",
                                'organised': "I've worked in an organised company (hospital, bank, retail "
                                             'chain)',
                                'none': 'No such experience'}},
 'availability': {'text': 'This needs to stay open roughly 8am–8pm every day. Can you manage that alongside '
                          'your other responsibilities?',
                  'options': {'full': 'Yes, fully available, family supports it',
                              'most_days': 'Available most days, can arrange cover for 1–2 days',
                              'part_time': 'I can only commit part-time',
                              'passive': "I'd expect it to mostly run on its own"}}}
