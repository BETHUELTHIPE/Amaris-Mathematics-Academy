# Manual tutor EFTs

Amaris, not this application, pays the tutor. Payfast remains a student-payment gateway. No payout provider, API key, refund or split-payment feature is used by this workflow.

The recording form is disabled by default. Before release, apply the additive migration, confirm the existing verified payment, delivered service and refund hold rules, exercise a synthetic acceptance case on isolated data and obtain the normal deployment approval. Enable `TUTOR_MANUAL_EFT_RECORDING_ENABLED=true` only on the intended environment after checking its ledger. Do not use real money in a test environment.

1. Sign in to Django Admin as an active Amaris superuser. Open **Tutor payouts**. Use only entries marked eligible in the ledger.
2. Independently confirm the original student payment in the gateway, that the service was delivered, and that the beneficiary is the verified tutor. A test payment does not qualify. Verify bank details through the academy's authorised process, not an email or chat message.
3. Pay the exact ZAR amount in Amaris's bank. This release records one full bank transfer per payout, not partial or combined payments. Check that the bank reports the transfer settled before recording it. Don't resend money if the confirmation page is interrupted; first look up the existing transfer in the bank and reconcile it.
4. In **Tutor payouts**, choose **Record settled EFT**. Enter the bank's unique transfer reference, settled amount, settlement date and time in South Africa, and the beneficiary account's last four digits. Confirm both checks. Do not paste a full bank account, authentication code, or PDF.
5. The system records who entered the settlement and when, marks the payout and its earning paid together, and makes the letterheaded confirmation available to the existing email worker. The receipt is an Amaris confirmation, not a bank-issued proof of payment.

Regular staff and tutors cannot record a payout. The ledger rejects held, reversed, refunded or already paid entries, wrong amounts or account endings, and reuse of a transfer reference. For reversals or corrections after a payment settles, reconcile against the bank and the audit trail; do not edit the paid record or issue a second transfer from this form.
