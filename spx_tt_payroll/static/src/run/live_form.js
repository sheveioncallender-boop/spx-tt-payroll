import { onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";

class PayrollLiveForm extends FormController {
    setup() {
        super.setup();
        const orm = useService("orm");
        let busy = false;
        let mounted = false;
        let timer;
        const update = async () => {
            const root = this.model.root;
            if (!mounted || busy || document.hidden || !root?.resId || document.querySelector(".modal.show")) {
                return;
            }
            busy = true;
            try {
                if (await root.isDirty()) {
                    return;
                }
                const scope = root.resModel === "spx.tt.payroll.dashboard" ? root.data.payroll_run_id : null;
                if (scope) {
                    await orm.call("spx.tt.payroll.run", "action_sync_sources", [[scope.id]]);
                } else if (["spx.tt.payroll.run", "spx.tt.payroll.run.employee"].includes(root.resModel)) {
                    await orm.call(root.resModel, "action_sync_sources", [[root.resId]]);
                }
                if (mounted && root === this.model.root && !(await root.isDirty())
                    && !document.querySelector(".modal.show")) {
                    await this.model.load();
                }
            } finally {
                busy = false;
            }
        };
        onMounted(() => {
            mounted = true;
            update();
            timer = setInterval(update, 60000);
            window.addEventListener("focus", update);
            document.addEventListener("visibilitychange", update);
        });
        onWillUnmount(() => {
            mounted = false;
            clearInterval(timer);
            window.removeEventListener("focus", update);
            document.removeEventListener("visibilitychange", update);
        });
    }
}
registry.category("views").add("tt_payroll_live_form", { ...formView, Controller: PayrollLiveForm });
