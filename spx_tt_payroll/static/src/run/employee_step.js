import { Component, xml } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

class EmployeeStep extends Component {
    static props = { ...standardWidgetProps, review: Boolean };
    static template = xml`<button type="button" class="btn btn-primary" t-on-click="showEmployees">
        <t t-if="props.review">Review Calculations</t><t t-else="">Confirm Attendance</t>
    </button>`;

    showEmployees(event) {
        const form = event.currentTarget.closest(".o_form_view");
        const tab = form.querySelector('[role="tab"][name="employees"]');
        tab?.click();
        requestAnimationFrame(() => {
            const table = form.querySelector('.o_field_widget[name="employee_line_ids"]');
            const actions = table?.querySelectorAll(this.props.review
                ? 'button[name="action_mark_reviewed"]' : 'button[name="action_open_attendance_note"], button[name="action_confirm_attendance"]');
            const next = Array.from(actions || []).find(button => button.getClientRects().length);
            (next || table)?.scrollIntoView({ block: "center" });
            (next || tab)?.focus({ preventScroll: true });
        });
    }
}

registry.category("view_widgets").add("tt_payroll_employee_step", {
    component: EmployeeStep,
    extractProps: ({ options }) => ({ review: Boolean(options.review) }),
});
