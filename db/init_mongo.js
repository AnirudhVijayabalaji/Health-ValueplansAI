// MongoDB Docker entrypoint initialization script (Member 2)
// Mirrors db/schema.py and db/indexes.py for fresh container startup.

const dbName = process.env.MONGO_INITDB_DATABASE || "expense_claims";
const targetDb = db.getSiblingDB(dbName);

targetDb.createCollection("employees", {
  validator: {
    $jsonSchema: {
      bsonType: "object",
      required: ["employee_id", "grade"],
      properties: {
        employee_id: { bsonType: "string", minLength: 1 },
        grade: { bsonType: "string", minLength: 1 },
        department: { bsonType: ["string", "null"] }
      }
    }
  },
  validationLevel: "strict",
  validationAction: "error"
});

targetDb.createCollection("claims", {
  validator: {
    $jsonSchema: {
      bsonType: "object",
      required: [
        "claim_id",
        "employee_id",
        "amount",
        "category",
        "bill_date",
        "pre_approved",
        "status"
      ],
      properties: {
        claim_id: { bsonType: "string", minLength: 1 },
        employee_id: { bsonType: "string", minLength: 1 },
        grade: { bsonType: ["string", "null"] },
        trip_purpose: { bsonType: ["string", "null"] },
        vendor: { bsonType: ["string", "null"] },
        bill_date: { bsonType: "string", pattern: "^\\d{4}-\\d{2}-\\d{2}$" },
        bill_number: { bsonType: ["string", "null"] },
        amount: { bsonType: ["double", "int", "decimal"], minimum: 0, exclusiveMinimum: true },
        category: {
          bsonType: "string",
          enum: ["meal", "travel", "lodging", "hotel", "flight", "transport", "cab", "supplies", "communication", "other"]
        },
        gst_number: { bsonType: ["string", "null"] },
        pre_approved: { bsonType: "bool" },
        status: { bsonType: "string", enum: ["pending", "approve", "reject", "needs_more_info"] }
      }
    }
  },
  validationLevel: "strict",
  validationAction: "error"
});

targetDb.createCollection("decision_audits", {
  validator: {
    $jsonSchema: {
      bsonType: "object",
      required: ["claim_id", "decision", "rule_number", "reason", "recorded_at"],
      properties: {
        claim_id: { bsonType: "string", minLength: 1 },
        decision: { bsonType: "string", enum: ["approve", "reject", "needs_more_info"] },
        rule_number: { bsonType: "string", minLength: 1 },
        reason: { bsonType: "string" },
        recorded_at: { bsonType: "string", minLength: 1 }
      }
    }
  },
  validationLevel: "strict",
  validationAction: "error"
});

targetDb.employees.createIndex({ employee_id: 1 }, { name: "idx_employees_employee_id_unique", unique: true });
targetDb.claims.createIndex({ claim_id: 1 }, { name: "idx_claims_claim_id_unique", unique: true });
targetDb.claims.createIndex(
  { vendor: 1, bill_number: 1, bill_date: 1 },
  {
    name: "idx_claims_unique_duplicate_bill",
    unique: true,
    partialFilterExpression: { bill_number: { $gt: "" } }
  }
);
targetDb.claims.createIndex(
  { employee_id: 1, bill_date: 1, category: 1 },
  { name: "idx_claims_emp_date_cat" }
);
targetDb.claims.createIndex({ status: 1, bill_date: -1 }, { name: "idx_claims_status_date" });
targetDb.decision_audits.createIndex({ claim_id: 1 }, { name: "idx_audits_claim_id_unique", unique: true });
targetDb.decision_audits.createIndex({ decision: 1, recorded_at: -1 }, { name: "idx_audits_decision_recorded" });
