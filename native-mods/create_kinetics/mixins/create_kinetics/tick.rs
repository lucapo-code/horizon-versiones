fn kin_tick(
    game: &mut crate::game::Game<'_>,
    pos: [i32; 3],
    entity: &mut horizon_client::mod_api::ModBlockEntity,
) {
    let host: &mut dyn horizon_client::mod_api::Host = game;
    crate::game::create_kin::tick(host, pos, entity);
}
