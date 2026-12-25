import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

export class MiqdarExposure extends Component {
    static template = "miqdar_cost.Exposure";
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = proxy({ status: "loading", data: null, error: "" });
        onWillStart(() => this.load());
    }

    async load() {
        const { params, context } = this.props.action;
        this.state.status = "loading";
        try {
            this.state.data = await this.orm.call("miqdar.contract", "get_purchase_exposure", [
                [params?.contract_id || context?.active_id],
            ]);
            this.state.status = "ready";
        } catch (error) {
            this.state.error = error.data?.message || "";
            this.state.status = "failed";
        }
    }

    open(model, id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("miqdar_cost.exposure", MiqdarExposure);
