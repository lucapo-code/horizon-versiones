fn kin_submit(
    game: &crate::game::Game<'_>,
    block: &str,
    state: horizon_client::mod_api::BlockStateId,
    entity: &horizon_client::mod_api::ModBlockEntity,
    draw: &mut horizon_client::mod_api::BlockEntityDraw,
) {
    let host: &dyn horizon_client::mod_api::Host = game;
    crate::game::create_kin::submit(host, block, state, entity, draw);
}
