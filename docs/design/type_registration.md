# Class hierarchy registration

The reflected parent declared by `V_META` or `V_META_NAMED` determines a class's
registration ancestry. The macros expose `meta_type` for the declaring class and
`meta_base_type` for its direct reflected parent. The reflected root uses
`vstd::meta::empty` as its parent.

## Registering a class

Declare metadata on each reflected class. Automatic registration checks that
`T::meta_type` names `T`, so inheriting a parent's `static_meta()` does not silently
reuse the parent's factory name.

`fn::OwnMetaRegisteredGameObject` checks the declaring type's identity.
`fn::MetaRegisteredGameObjectHierarchy` additionally checks the full reflected
chain: each parent is an unambiguous public game-object base with its own
metadata, and only `CGameObject` terminates at `vstd::meta::empty`.

```cpp
CTypes::register_type<CButton>();
CTypes::register_type_metadata<CWrapper<CPotion>>();
```

`register_type_metadata<T>()` registers serializers, type categories, and direct
conversions between `T` and every reflected ancestor. It supports abstract types
and types requiring constructor arguments. `register_type<T>()` additionally
registers a default builder and requires default construction. The explicit-base
overloads remain available for existing custom metadata and test fixtures.
Factory registration still requires an own `meta_type` identity when the explicit
overload is used; metadata-only explicit registration supports legacy probes
that inherit metadata.

`CObjectHandler`, `CEventHandler`, and `CRngHandler` are legacy runtime services
with inherited `CGameObject` metadata. Their owning registration unit uses
`register_type_metadata<Service, CGameObject>()` to retain their codecs and
conversions without installing default builders. A builder for one of these
services would reuse the `CGameObject` name. They remain runtime-only exclusions
and do not acquire new metadata names or content factories.

Ancestor conversion registration covers `shared_ptr<T>`, `set<shared_ptr<T>>`, and
`map<string, shared_ptr<T>>` in both directions. Keep direct ancestor conversions:
relying only on immediate-parent conversion edges would require intermediate
erased values and, for collections, intermediate containers.

## Gameplay construction policy

`src/core/CGameplayTypeTable.h` lists classes that gameplay may construct:

```cpp
FN_TYPE(CSmallWeapon)
FN_WRAPPED(CPotion)
```

Keep one row per line. The content validator and runtime registration reports read
this catalog directly. Ancestor arguments belong in the class's metadata rather
than in the catalog.

`FN_TYPE(T)` installs the native gameplay class. `FN_WRAPPED(T)` also installs the
corresponding wrapper metadata and factory and participates in the existing
Python constructor downcast dispatch. This flag does not enumerate every Python
trampoline: equipment classes also use `CWrapper<T>` and `py::init_alias()` in
their bindings while retaining ordinary `FN_TYPE` rows. Keep those binding
choices explicit.

Metadata registration alone does not install gameplay factories in a game.
`registerGameplayTypes(game)` attaches them through the game's `CObjectHandler`.
Being reflected or default-constructible does not by itself make a class available
as gameplay content. Runtime-only classes remain covered by
`scripts/type_registration_exclusions.json`.

## Registration ownership and compatibility

Keep the native and Python-extension metadata registration entry points. On Linux
the extension and native library can resolve different conversion registries;
`CModule.cpp` therefore registers `CMap`, `CStats`, `CDamage`, and gameplay metadata
in the extension as well. A process-wide initialization guard cannot replace
those registrations without first establishing shared registry ownership.

Factories remain scoped to `CObjectHandler`. Persistent registrations keep the
first constructor; map scripts may replace previous map-owned constructors but
cannot replace persistent registrations. Native factories continue through
`registerNativeType()`.

Keep metadata names, wrapper names, Python class names, and JSON factory keys
stable. Saved objects use those identities when reconstructed. Changing the
registration syntax does not require changing content or saved data.

## Validation

The registration tests cover inferred ancestors, both conversion directions,
pointer and collection forms, missing own metadata, abstract types, and the
metadata/factory boundary. Python equipment callbacks and fresh-process save/load
checks protect the binding and native-library boundary. Run the content validator
and registration-report tests when changing the catalog or its consumers.
