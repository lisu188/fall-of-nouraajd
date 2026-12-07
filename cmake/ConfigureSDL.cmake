# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later

find_package(SDL3 3.2.12 CONFIG REQUIRED COMPONENTS SDL3-shared)
find_package(SDL3_image 3.2 CONFIG REQUIRED COMPONENTS SDL3_image-shared)
find_package(SDL3_ttf 3.2 CONFIG REQUIRED COMPONENTS SDL3_ttf-shared)
set(GAME_SDL_LIBS SDL3::SDL3-shared SDL3_image::SDL3_image-shared SDL3_ttf::SDL3_ttf-shared)
set(GAME_SDL_EXECUTABLE_LIBS SDL3::SDL3-shared)
