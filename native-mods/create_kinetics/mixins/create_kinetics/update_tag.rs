fn kin_update_tag(
    entity: &horizon_client::mod_api::ModBlockEntity,
    tag: &mut Option<horizon_client::mod_api::Compound>,
) {
    crate::game::create_kin::update_tag(entity, tag);
}
