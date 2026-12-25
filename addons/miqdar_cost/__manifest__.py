{
    "name": "Miqdar Purchase Exposure",
    "summary": "Internal view of purchase commitments and billed cost for one project",
    "version": "20.0.1.0.0",
    "category": "Services/Project",
    "author": "Ramez Wael",
    "license": "Other proprietary",
    "depends": ["miqdar_core", "project_purchase"],
    "data": ["security/groups.xml", "views/cost_views.xml"],
    "assets": {"web.assets_backend": ["miqdar_cost/static/src/**/*"]},
}
