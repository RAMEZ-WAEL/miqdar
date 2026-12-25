import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

/**
 * Explains the distance between the site request and the current installment.
 * The view only reads. The preview runs on the server and stores nothing.
 */
export class MiqdarTrace extends Component {
    static template = "miqdar_core.Trace";
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.request = 0;
        this.state = proxy({
            status: "loading",
            error: "",
            data: null,
            open: "",
            accepted: {},
            approve: {},
            preview: null,
            previewError: "",
            previewing: false,
        });
        onWillStart(() => this.load(this.certificateId));
    }

    get certificateId() {
        const action = this.props.action;
        return action.params?.certificate_id || action.context?.active_id;
    }

    async load(certificateId) {
        const request = ++this.request;
        this.state.status = "loading";
        this.state.error = "";
        try {
            const data = await this.orm.call("miqdar.certificate", "get_trace", [[certificateId]]);
            if (request !== this.request) {
                return; // a later click already asked for another certificate
            }
            this.current = certificateId;
            this.state.data = data;
            this.state.open = "";
            this.resetPreview();
            this.state.status = "ready";
        } catch (error) {
            if (request !== this.request) {
                return;
            }
            this.state.status = error.exceptionName?.endsWith("AccessError") ? "denied" : "failed";
            this.state.error = error.data?.message || "";
        }
    }

    retry() {
        this.load(this.current || this.certificateId);
    }

    toggle(code) {
        this.state.open = this.state.open === code ? "" : code;
    }

    stepSign(step) {
        return step.kind === "less" ? "−" : "=";
    }

    barStyle(step) {
        const top = Number(this.state.data.headline.requested.value) || 1;
        const share = Math.max(0, Math.min(100, (Number(step.amount.value) / top) * 100));
        return `inline-size: ${share}%`;
    }

    openRecord(record) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: record.model,
            res_id: record.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    resetPreview() {
        this.state.accepted = Object.fromEntries(
            this.state.data.what_if.map((line) => [line.id, line.accepted])
        );
        this.state.approve = {};
        this.state.preview = null;
        this.state.previewError = "";
    }

    setAccepted(line, ev) {
        this.state.accepted[line.id] = ev.target.value;
    }

    setApproved(line, ev) {
        this.state.approve[line.id] = ev.target.checked;
        this.state.accepted[line.id] = ev.target.checked ? line.requested : "0";
    }

    async runPreview() {
        if (this.state.previewing) {
            return;
        }
        this.state.previewing = true;
        this.state.previewError = "";
        try {
            const approve = this.state.data.what_if
                .filter((line) => this.state.approve[line.id])
                .map((line) => line.id);
            this.state.preview = await this.orm.call("miqdar.certificate", "what_if", [
                [this.state.data.certificate.id],
                { ...this.state.accepted },
                approve,
            ]);
        } catch (error) {
            // Keep what the user typed, only explain the problem.
            this.state.previewError = error.data?.message || _t("The preview failed. Try again.");
        } finally {
            this.state.previewing = false;
        }
    }
}

registry.category("actions").add("miqdar_core.trace", MiqdarTrace);
