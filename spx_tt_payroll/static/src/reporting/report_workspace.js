import { Component, markup, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { Mutex } from "@web/core/utils/concurrency";
import { useBus, useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { SearchBar } from "@web/search/search_bar/search_bar";
import { WithSearch } from "@web/search/with_search/with_search";
import { useSetupAction } from "@web/search/action_hook";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const MODEL = "spx.tt.payroll.reporting";

class PayrollStatement extends Component {
    static template = "spx_tt_payroll.PayrollStatement";
    static components = { Layout, SearchBar, Dropdown, DropdownItem };
    static props = { wizardId: Number };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ report: null, pending: 0, failed: false });
        this.wizardId = this.props.wizardId;
        this.queue = new Mutex();
        onWillStart(() => this.refresh());
        useBus(this.env.searchModel, "update", () => this.refresh());
        useSetupAction({ getLocalState: () => ({ payrollReportId: this.wizardId }) });
    }

    refresh(kind = false, period = false) {
        this.state.pending++;
        return this.queue.exec(async () => {
            try {
                const search = this.env.searchModel;
                const caption = search.facets.map(facet =>
                    [facet.title, facet.values.join(" / ")].filter(Boolean).join(": ")
                ).join(" · ");
                const report = await this.orm.call(MODEL, "workspace_render", [
                    [this.wizardId], search.domain, caption, kind, period,
                ]);
                this.wizardId = report.id;
                this.state.report = report;
                this.state.failed = false;
            } catch (error) {
                this.state.failed = true;
                throw error;
            } finally {
                this.state.pending--;
            }
        });
    }

    get reportBody() {
        return markup(this.state.report.html);
    }

    async options() {
        const action = await this.orm.call(MODEL, "action_workspace_filters", [[this.wizardId]]);
        return this.action.doAction(action, { onClose: () => this.refresh() });
    }

    async perform(method) {
        if (this.state.pending || this.state.failed) {
            return;
        }
        const action = await this.orm.call(MODEL, method, [[this.wizardId]]);
        return this.action.doAction(action);
    }
}

class PayrollReports extends Component {
    static template = "spx_tt_payroll.PayrollReports";
    static props = { ...standardActionServiceProps };
    static components = { WithSearch, PayrollStatement };

    setup() {
        const orm = useService("orm");
        onWillStart(async () => {
            const id = this.props.state?.payrollReportId || this.props.action.params?.wizard_id || false;
            this.start = await orm.call(MODEL, "workspace_start", [id]);
        });
    }
}

registry.category("actions").add("spx_tt_payroll.report_workspace", PayrollReports);
