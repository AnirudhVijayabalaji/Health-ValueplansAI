# Corporate Travel & Expense Policy (v1.0)

## Rule 1: Duplicate Bill Prohibition
Every expense claim must correspond to a unique vendor bill (`bill_number` + `vendor` + `bill_date` + `amount`). Any duplicate submission (`is_duplicate = true`) must be **rejected** immediately.

## Rule 2: Daily Meal Cap
Employees are entitled to a maximum daily meal reimbursement of **₹1,500** per calendar day (`bill_date`). If the current claim amount plus prior approved/pending meal claims for the same `employee_id` and `bill_date` exceeds ₹1,500, the claim must be **rejected**.

## Rule 3: Mandatory Receipt & GST Details
All claims must include `amount`, `bill_date`, `bill_number`, `vendor`, and `category`. Claims above ₹2,500 for lodging, meals, or travel must include a valid `gst_number`. If any required field is missing (`missing_fields` non-empty), the decision must be **needs_more_info**.

## Rule 4: Travel Date Window
Expenses must be incurred within the approved `travel_dates` (`start` to `end` inclusive). Claims dated outside the approved travel window must be **rejected**.

## Rule 5: Grade-Based Lodging & Travel Limits
- **Grade A / B (Junior/Mid)**: Domestic economy travel only; lodging capped at ₹4,000/night.
- **Grade C / D (Senior/Exec)**: Business-class allowed for flights > 4 hours; lodging capped at ₹8,000/night.
Claims exceeding grade limits must be **rejected**.

## Rule 6: Prohibited Categories
Alcohol, personal entertainment, spa/wellness, and fines/penalties are strictly non-reimbursable and must be **rejected**.

## Rule 7: Kickoff Rule — Weekend & Holiday Meals
Meals claimed on weekends or public holidays require explicit `trip_purpose` mentioning client meeting or emergency travel; otherwise mark **needs_more_info**.
