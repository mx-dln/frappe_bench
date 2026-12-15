frappe.pages["communications"].on_page_load = function(wrapper) {
    const page = frappe.ui.make_app_page({parent: wrapper, title: __("Conversations"), single_column: true});
    page.main.addClass("contact-hub-page");
    wrapper.contact_hub = window.ContactHub.mount(page.main[0], {full: true});
};
frappe.pages["communications"].on_page_show = function(wrapper) {
    wrapper.contact_hub?.select(frappe.route_options?.contact || null);
    frappe.route_options = null;
};
