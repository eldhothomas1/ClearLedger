import type { RecurringPayment } from "../types";
import { formatCurrency } from "./SummaryCards";

type Props = {
  payments: RecurringPayment[];
};

function formatDate(value: string) {
  return new Date(`${value}T00:00:00`).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

export default function RecurringPayments({ payments }: Props) {
  return (
    <section className="panel recurring-panel">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Recurring activity</p>
          <h2>Expected payments</h2>
        </div>
        <span>{payments.length} detected</span>
      </div>

      {payments.length === 0 ? (
        <p className="empty-message">
          Add at least three consistent payments to detect a recurring pattern.
        </p>
      ) : (
        <div className="recurring-list">
          {payments.map((payment) => (
            <article className="recurring-card" key={`${payment.merchant}-${payment.frequency}`}>
              <div>
                <strong>{payment.merchant}</strong>
                <span>{payment.category}</span>
              </div>
              <div>
                <strong>{formatCurrency(payment.average_amount)}</strong>
                <span>{payment.frequency}</span>
              </div>
              <div>
                <strong>{formatDate(payment.next_expected_date)}</strong>
                <span>next expected</span>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
