function [ProbeSpec, ReceiveSpec, ReconSpec] = initializeImageReconstruction( ...
    ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec)
% Initialize EchoFrame reconstruction geometry and kernels.
%
% Parameters
% ----------
% ProbeSpec : struct
%     EchoFrame probe specification.
% TransmitSpec : struct
%     EchoFrame transmit specification.
% ReceiveSpec : struct
%     EchoFrame receive specification.
% ReconSpec : struct
%     EchoFrame reconstruction specification.
%
% Returns
% -------
% ProbeSpec : struct
%     Unmodified probe specification.
% ReceiveSpec : struct
%     Unmodified receive specification.
% ReconSpec : struct
%     Reconstruction spec with initialized fields.

% SPDX-License-Identifier: LGPL-3.0-or-later
% Adapted and modified from EchoFrame (https://github.com/BrainEchoLab/EchoFrame),
% echoframe/matlab/core/imaging/initialize_image_reconstruction.m.
% Copyright (c) 2022-2026 EchoFrame Contributors. Unlike the rest of Effusive,
% this file is under the GNU Lesser General Public License, version 3 or
% later: see LICENSES/LGPL-3.0-or-later.txt.

    switch ReconSpec.method
        case 'Fourier'
            nz = double(ReceiveSpec.nSamplesIQ) + double(ReconSpec.extra_voxels_z);
            nz = nz + rem(nz, 2);
            nx = double(ReceiveSpec.nChannels) + double(ReconSpec.extra_voxels_x);
            nx = nx + rem(nx, 2);
            ReconSpec.nz = int32(nz);
            ReconSpec.nx = int32(nx);

            % Normalized as EchoFrame does, so the flat part of the window is 1.
            tempKernel = gausswin(30, 5)';
            tempKernel = tempKernel ./ sum(tempKernel);
            zerosSamplesStart = zeros(1, round(10 * ReceiveSpec.samples_per_wavelength));
            zerosSamplesEnd = zeros(1, round(3 * ReceiveSpec.samples_per_wavelength));
            tgc = ones(1, ReceiveSpec.nSamplesIQ - numel(zerosSamplesStart) - numel(zerosSamplesEnd));
            ReconSpec.tgcVector = convn([zerosSamplesStart tgc zerosSamplesEnd], tempKernel, 'same');
            ReconSpec = effusive.echoframe.prepareFourierBeamforming( ...
                ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec ...
            );
        otherwise
            error('Unsupported ReconSpec.method: %s', ReconSpec.method);
    end

    nElementRf = double(ReceiveSpec.nChannels);
    ReconSpec.xAxis = linspace( ...
        -(nElementRf / 2) * ProbeSpec.pitchX, ...
        (nElementRf / 2) * ProbeSpec.pitchX, ...
        nx ...
    ) * 1e3;
    % `actualEndDepthMm` is an absolute depth that already includes the start depth.
    ReconSpec.zAxis = linspace( ...
        ReceiveSpec.startDepthMm, ReceiveSpec.actualEndDepthMm, nz ...
    );
    ReconSpec.imageSize = [nz nx];
    ReconSpec.number_of_sensors_x = ProbeSpec.nElementsX;
    ReconSpec.pitch_x = ProbeSpec.pitchX;
end
